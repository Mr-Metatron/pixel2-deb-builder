// SPDX-License-Identifier: MIT
#define _GNU_SOURCE

#include <arpa/inet.h>
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <ifaddrs.h>
#include <limits.h>
#include <linux/nl80211.h>
#include <locale.h>
#include <math.h>
#include <net/if.h>
#include <net/route.h>
#include <poll.h>
#include <pwd.h>
#include <spawn.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/time.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <wchar.h>

#include <json-c/json.h>
#include <netlink/genl/ctrl.h>
#include <netlink/genl/genl.h>
#include <netlink/route/addr.h>
#include <systemd/sd-bus.h>

#define PANEL "/sys/class/backlight/c994000.dsi.0/"
#define BMS "/sys/class/power_supply/bms/"
#define CHARGER "/sys/class/power_supply/pmi8998-charger/"
#define WATCHDOG "/sys/class/watchdog/watchdog0/"
#define BACKING "/run/pixel2-backing"
#define SOCKET_PATH "/run/pixel2-control-center/daemon.sock"
#define SYSTEMD "org.freedesktop.systemd1"
#define MANAGER SYSTEMD ".Manager"
#define SYSTEMD_PATH "/org/freedesktop/systemd1"
#define LOGIN "org.freedesktop.login1"
#define LOGIN_PATH "/org/freedesktop/login1"
#define COUNT(items) (sizeof(items) / sizeof((items)[0]))

typedef struct json_object Json;

struct daemon {
    char root[PATH_MAX];
    bool live;
    char slot[2];
    bool previous_cpu;
    uint64_t total_ticks;
    uint64_t idle_ticks;
};

static const char *const interfaces[] = {"wlan0", "usb0", "rmnet_ipa0", "ap0"};
enum { WLAN, USB, CELL, AP };
static const char *const radio_units[] = {
    "pixel2-cellular.service", "pixel2-hotspot.service", "pixel2-bluetooth.service",
};

static FILE *open_root(const struct daemon *daemon, const char *name, const char *mode)
{
    char path[PATH_MAX];
    if (snprintf(path, sizeof(path), "%s%s", daemon->root, name) >= (int)sizeof(path)) {
        errno = ENAMETOOLONG;
        return NULL;
    }
    return fopen(path, mode);
}

static char *read_line(FILE *file, char *buffer, size_t size)
{
    if (!fgets(buffer, size, file))
        return NULL;
    size_t length = strlen(buffer);
    while (length && isspace((unsigned char)buffer[length - 1]))
        buffer[--length] = '\0';
    while (isspace((unsigned char)*buffer))
        buffer++;
    return buffer;
}

static char *read_text(const struct daemon *daemon, const char *name, char *buffer, size_t size)
{
    FILE *file = open_root(daemon, name, "re");
    if (!file)
        return NULL;
    char *value = read_line(file, buffer, size);
    fclose(file);
    return value;
}

static bool is(const char *value, const char *expected)
{
    return value && strcmp(value, expected) == 0;
}

static double number(const char *value)
{
    char *end;
    if (!value)
        return NAN;
    errno = 0;
    double result = strtod(value, &end);
    return end != value && !errno && isfinite(result) ? result : NAN;
}

static double read_number(const struct daemon *daemon, const char *path)
{
    char buffer[128];
    return number(read_text(daemon, path, buffer, sizeof(buffer)));
}

static Json *num(double value)
{
    return isfinite(value) ? json_object_new_double(value) : NULL;
}

static Json *str(const char *value)
{
    return value ? json_object_new_string(value) : NULL;
}

static Json *member(Json *object, const char *key)
{
    return json_object_object_get(object, key);
}

static const char *string_value(Json *value)
{
    if (!json_object_is_type(value, json_type_string))
        return NULL;
    const char *text = json_object_get_string(value);
    return strlen(text) == (size_t)json_object_get_string_len(value) ? text : NULL;
}

static Json *parse_object(const char *text, size_t length)
{
    struct json_tokener *tokener = json_tokener_new();
    json_tokener_set_flags(tokener, JSON_TOKENER_STRICT | JSON_TOKENER_VALIDATE_UTF8);
    Json *result = json_tokener_parse_ex(tokener, text, (int)length);
    if (json_tokener_get_error(tokener) != json_tokener_success ||
        !json_object_is_type(result, json_type_object)) {
        json_object_put(result);
        result = NULL;
    }
    json_tokener_free(tokener);
    return result;
}

static Json *read_json(const struct daemon *daemon, const char *path)
{
    FILE *file = open_root(daemon, path, "re");
    if (!file)
        return NULL;
    char buffer[4096];
    size_t length = fread(buffer, 1, sizeof(buffer), file);
    bool complete = feof(file);
    fclose(file);
    return complete ? parse_object(buffer, length) : NULL;
}

static struct timespec clock_now(clockid_t clock)
{
    struct timespec now;
    if (clock_gettime(clock, &now) < 0) {
        perror("clock_gettime");
        exit(EXIT_FAILURE);
    }
    return now;
}

static int64_t monotonic_ms(void)
{
    struct timespec now = clock_now(CLOCK_MONOTONIC);
    return (int64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

static int poll_until(struct pollfd *fds, nfds_t count, int64_t deadline)
{
    int result;
    do {
        int64_t remaining = deadline - monotonic_ms();
        if (remaining <= 0)
            return 0;
        result = poll(fds, count, (int)remaining);
    } while (result < 0 && errno == EINTR);
    return result;
}

static bool wait_child(pid_t pid)
{
    int status;
    pid_t result;
    do {
        result = waitpid(pid, &status, 0);
    } while (result < 0 && errno == EINTR);
    return result == pid && WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

static void read_slot(struct daemon *daemon)
{
    int pipefd[2];
    if (pipe2(pipefd, O_CLOEXEC) < 0)
        return;

    posix_spawn_file_actions_t actions;
    int result = posix_spawn_file_actions_init(&actions);
    pid_t pid;
    if (result == 0) {
        result = posix_spawn_file_actions_adddup2(&actions, pipefd[1], STDOUT_FILENO);
        char *args[] = {"/usr/bin/qbootctl", "-c", NULL};
        if (result == 0)
            result = posix_spawn(&pid, args[0], &actions, NULL, args, environ);
        posix_spawn_file_actions_destroy(&actions);
    }
    close(pipefd[1]);
    if (result == 0) {
        FILE *file = fdopen(pipefd[0], "r");
        char buffer[128];
        char *line = file ? read_line(file, buffer, sizeof(buffer)) : NULL;
        if (file)
            fclose(file);
        else
            close(pipefd[0]);
        if (wait_child(pid) && (is(line, "Current slot: _a") || is(line, "Current slot: _b")))
            daemon->slot[0] = (char)toupper((unsigned char)line[strlen(line) - 1]);
    } else {
        close(pipefd[0]);
    }
}

static sd_bus *open_bus(void)
{
    sd_bus *bus = NULL;
    if (sd_bus_open_system(&bus) < 0)
        return NULL;
    sd_bus_set_method_call_timeout(bus, 1000000);
    return bus;
}

static sd_bus_message *find_unit(sd_bus *bus, const char *unit)
{
    sd_bus_message *reply = NULL;
    if (bus && sd_bus_call_method(bus, SYSTEMD, SYSTEMD_PATH, MANAGER,
                                  "GetUnit", NULL, &reply, "s", unit) >= 0)
        return reply;
    return NULL;
}

static bool unit_active(sd_bus *bus, const char *unit)
{
    sd_bus_message *reply = find_unit(bus, unit);
    const char *path;
    char *state = NULL;
    if (reply && sd_bus_message_read(reply, "o", &path) > 0)
        sd_bus_get_property_string(bus, SYSTEMD, path, SYSTEMD ".Unit", "ActiveState", NULL, &state);
    bool active = is(state, "active");
    free(state);
    sd_bus_message_unref(reply);
    return active;
}

static bool parse_endpoint(const char *text, struct sockaddr_in *address)
{
    char host[INET_ADDRSTRLEN];
    unsigned int port;
    char extra;
    if (sscanf(text, "%15[0-9.]:%u%c", host, &port, &extra) != 2 || !port || port > UINT16_MAX)
        return false;
    address->sin_family = AF_INET;
    address->sin_port = htons((uint16_t)port);
    return inet_pton(AF_INET, host, &address->sin_addr) == 1;
}

static struct sockaddr_in lxc_backend(sd_bus *bus)
{
    static const char unit[] = "pixel2-lxc-usb-publish.service";
    struct sockaddr_in address = {0};
    if (!unit_active(bus, "lxc-net.service") || !unit_active(bus, unit))
        return address;

    // Probe the current destination of the forwarding rule, including systemd overrides.
    sd_bus_message *reply = find_unit(bus, unit);
    sd_bus_message *commands = NULL;
    const char *path;
    const char *signature = "sasbttttuii";
    if (reply && sd_bus_message_read(reply, "o", &path) > 0 &&
        sd_bus_get_property(bus, SYSTEMD, path, SYSTEMD ".Service", "ExecStart",
                            NULL, &commands, "a(sasbttttuii)") >= 0 &&
        sd_bus_message_enter_container(commands, 'a', "(sasbttttuii)") > 0) {
        while (sd_bus_message_enter_container(commands, 'r', signature) > 0) {
            const char *argument;
            if (sd_bus_message_skip(commands, "s") < 0 ||
                sd_bus_message_enter_container(commands, 'a', "s") <= 0)
                break;
            while (sd_bus_message_read(commands, "s", &argument) > 0) {
                if (is(argument, "--to-destination") &&
                    sd_bus_message_read(commands, "s", &argument) > 0 &&
                    parse_endpoint(argument, &address))
                    goto done;
            }
            if (sd_bus_message_exit_container(commands) < 0 ||
                sd_bus_message_skip(commands, "bttttuii") < 0 ||
                sd_bus_message_exit_container(commands) < 0)
                break;
        }
    }
done:
    sd_bus_message_unref(commands);
    sd_bus_message_unref(reply);
    return address;
}

enum { SSH, DOCKER, LXC, PROXY, WEB, ENDPOINTS };

static Json *http_status(char *response, size_t length)
{
    int status;
    char *body = strstr(response, "\r\n\r\n");
    if (!body || sscanf(response, "HTTP/%*d.%*d %d", &status) != 1 || status != 200)
        return NULL;
    body += 4;
    Json *result = parse_object(body, length - (size_t)(body - response));
    Json *core;
    if (result && json_object_object_get_ex(result, "active_core", &core))
        return result;
    json_object_put(result);
    return NULL;
}

static void close_poll_fd(struct pollfd *fd)
{
    close(fd->fd);
    fd->fd = -1;
}

static Json *endpoints(struct sockaddr_in backend, bool connected[ENDPOINTS])
{
    const uint16_t ports[ENDPOINTS] = {22, 8081, 0, 9090, 9091};
    static const char request[] = "GET /api/status HTTP/1.0\r\nHost: 127.0.0.1:9091\r\n\r\n";
    char response[65537];
    size_t sent = 0, received = 0;
    bool sent_request = false;
    Json *status = NULL;
    struct pollfd fds[ENDPOINTS];
    int64_t deadline = monotonic_ms() + 150;

    for (size_t i = 0; i < ENDPOINTS; i++) {
        struct sockaddr_in address = {
            .sin_family = AF_INET,
            .sin_addr.s_addr = htonl(INADDR_LOOPBACK),
            .sin_port = htons(ports[i]),
        };
        if (i == LXC)
            address = backend;
        fds[i] = (struct pollfd){.fd = -1, .events = POLLOUT};
        if (address.sin_family != AF_INET)
            continue;
        fds[i].fd = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
        if (fds[i].fd >= 0 && connect(fds[i].fd, (struct sockaddr *)&address, sizeof(address)) < 0 &&
            errno != EINPROGRESS)
            close_poll_fd(&fds[i]);
    }

    for (;;) {
        bool pending = false;
        for (size_t i = 0; i < COUNT(fds); i++)
            pending |= fds[i].fd >= 0;
        if (!pending || poll_until(fds, COUNT(fds), deadline) <= 0)
            break;
        for (size_t i = 0; i < COUNT(fds); i++) {
            struct pollfd *fd = &fds[i];
            if (!fd->revents)
                continue;
            if (!connected[i]) {
                int error;
                socklen_t size = sizeof(error);
                if (getsockopt(fd->fd, SOL_SOCKET, SO_ERROR, &error, &size) < 0 || error) {
                    close_poll_fd(fd);
                    continue;
                }
                connected[i] = true;
                if (i != WEB) {
                    close_poll_fd(fd);
                    continue;
                }
            }
            if (!sent_request) {
                ssize_t bytes = send(fd->fd, request + sent, sizeof(request) - 1 - sent, MSG_NOSIGNAL);
                if (bytes < 0 && (errno == EAGAIN || errno == EINTR))
                    continue;
                if (bytes <= 0) {
                    close_poll_fd(fd);
                    continue;
                }
                sent += (size_t)bytes;
                if (sent == sizeof(request) - 1) {
                    sent_request = true;
                    fd->events = POLLIN;
                }
                continue;
            }
            ssize_t bytes = recv(fd->fd, response + received, sizeof(response) - 1 - received, 0);
            if (bytes < 0 && (errno == EAGAIN || errno == EINTR))
                continue;
            if (bytes > 0)
                received += (size_t)bytes;
            response[received] = '\0';
            if (bytes >= 0)
                status = http_status(response, received);
            if (status || bytes <= 0 || received == sizeof(response) - 1)
                close_poll_fd(fd);
        }
    }
    for (size_t i = 0; i < COUNT(fds); i++)
        if (fds[i].fd >= 0)
            close_poll_fd(&fds[i]);
    return status;
}

struct link {
    bool exists;
    bool up;
    char state[32];
    Json *v4;
    Json *v6;
};

struct ipv6_addresses {
    struct link *links;
    unsigned int indices[COUNT(interfaces)];
    Json *wifi[4];
};

static void append_ipv6(struct nl_object *object, void *data)
{
    struct ipv6_addresses *addresses = data;
    struct rtnl_addr *entry = (struct rtnl_addr *)object;
    if (rtnl_addr_get_family(entry) != AF_INET6)
        return;
    unsigned int index = (unsigned int)rtnl_addr_get_ifindex(entry);
    struct nl_addr *local = rtnl_addr_get_local(entry);
    if (!local || nl_addr_get_len(local) != sizeof(struct in6_addr))
        return;
    for (size_t i = 0; i < COUNT(interfaces); i++) {
        if (addresses->indices[i] != index)
            continue;
        const struct in6_addr *raw = nl_addr_get_binary_addr(local);
        char address[INET6_ADDRSTRLEN];
        if (!inet_ntop(AF_INET6, raw, address, sizeof(address)))
            return;
        json_object_array_add(addresses->links[i].v6, str(address));
        if (i == WLAN && rtnl_addr_get_scope(entry) == RT_SCOPE_UNIVERSE && !IN6_IS_ADDR_LINKLOCAL(raw)) {
            unsigned int flags = rtnl_addr_get_flags(entry);
            bool deprecated = (flags & IFA_F_DEPRECATED) || rtnl_addr_get_preferred_lifetime(entry) == 0;
            size_t priority = 2 * deprecated + !!(flags & IFA_F_TEMPORARY);
            json_object_array_add(addresses->wifi[priority], str(address));
        }
        return;
    }
}

static void socket_timeout(struct nl_sock *socket)
{
    struct timeval timeout = {.tv_usec = 100000};
    setsockopt(nl_socket_get_fd(socket), SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
}

static bool link_state(const struct daemon *daemon, size_t i, struct link *link)
{
    char path[128], buffer[64];
    snprintf(path, sizeof(path), "/sys/class/net/%s/operstate", interfaces[i]);
    const char *state = read_text(daemon, path, buffer, sizeof(buffer));
    if (!state) {
        strcpy(link->state, "Unavailable");
        return false;
    }
    snprintf(link->state, sizeof(link->state), "%s", state);
    for (char *c = link->state; *c; c++)
        *c = (char)toupper((unsigned char)*c);
    snprintf(path, sizeof(path), "/sys/class/net/%s/flags", interfaces[i]);
    const char *flags = read_text(daemon, path, buffer, sizeof(buffer));
    link->up = flags && (strtoul(flags, NULL, 0) & 0x10000); // Linux IFF_LOWER_UP.
    snprintf(path, sizeof(path), "/sys/class/net/%s/carrier", interfaces[i]);
    link->up |= is(read_text(daemon, path, buffer, sizeof(buffer)), "1");
    return true;
}

static bool collect_links(const struct daemon *daemon, struct link links[], Json *wifi)
{
    struct ipv6_addresses addresses = {.links = links};
    for (size_t i = 0; i < COUNT(interfaces); i++) {
        links[i].exists = link_state(daemon, i, &links[i]);
        links[i].v4 = json_object_new_array();
        links[i].v6 = json_object_new_array();
        if (daemon->live && links[i].exists)
            addresses.indices[i] = if_nametoindex(interfaces[i]);
    }
    if (!daemon->live)
        return true;
    struct ifaddrs *entries;
    bool available = getifaddrs(&entries) == 0;
    if (available) {
        for (struct ifaddrs *entry = entries; entry; entry = entry->ifa_next) {
            if (!entry->ifa_addr || entry->ifa_addr->sa_family != AF_INET)
                continue;
            for (size_t i = 0; i < COUNT(interfaces); i++) {
                if (!links[i].exists || !is(entry->ifa_name, interfaces[i]))
                    continue;
                const struct sockaddr_in *in = (const struct sockaddr_in *)entry->ifa_addr;
                char address[INET_ADDRSTRLEN];
                if (inet_ntop(AF_INET, &in->sin_addr, address, sizeof(address)))
                    json_object_array_add(links[i].v4, str(address));
            }
        }
        freeifaddrs(entries);
    }

    for (size_t i = 0; i < COUNT(addresses.wifi); i++)
        addresses.wifi[i] = json_object_new_array();
    struct nl_sock *socket = nl_socket_alloc();
    struct nl_cache *cache = NULL;
    if (socket && nl_connect(socket, NETLINK_ROUTE) == 0) {
        socket_timeout(socket);
        if (rtnl_addr_alloc_cache(socket, &cache) == 0)
            nl_cache_foreach(cache, append_ipv6, &addresses);
    }
    nl_cache_free(cache);
    nl_socket_free(socket);
    for (size_t i = 0; i < COUNT(addresses.wifi); i++) {
        Json *group = addresses.wifi[i];
        for (size_t j = 0; j < json_object_array_length(group); j++)
            json_object_array_add(wifi, json_object_get(json_object_array_get_idx(group, j)));
        json_object_put(group);
    }
    return available;
}

struct default_route {
    unsigned int metric;
    size_t link;
    char gateway[INET6_ADDRSTRLEN];
};

static int compare_routes(const void *left, const void *right)
{
    unsigned int first = ((const struct default_route *)left)->metric;
    unsigned int second = ((const struct default_route *)right)->metric;
    return (first > second) - (first < second);
}

static size_t read_routes(const struct daemon *daemon, int family,
                          struct default_route routes[], size_t capacity)
{
    FILE *file = open_root(daemon, family == AF_INET ? "/proc/net/route" : "/proc/net/ipv6_route", "re");
    if (!file)
        return 0;
    char line[512], name[IF_NAMESIZE];
    size_t count = 0;
    while (count < capacity && fgets(line, sizeof(line), file)) {
        unsigned int metric, flags;
        char gateway[INET6_ADDRSTRLEN] = "";
        if (family == AF_INET) {
            unsigned int destination, next, mask;
            if (sscanf(line, "%15s %x %x %x %*u %*u %u %x", name, &destination, &next,
                       &flags, &metric, &mask) != 6 || destination || mask || !(flags & RTF_UP))
                continue;
            struct in_addr address = {.s_addr = htole32(next)};
            if ((flags & RTF_GATEWAY) && (ntohl(address.s_addr) >> 16) != 0xa9fe)
                inet_ntop(family, &address, gateway, sizeof(gateway));
        } else {
            unsigned int destination_prefix, source_prefix;
            char raw[33];
            if (sscanf(line, "%*32s %x %*32s %x %32[0-9a-f] %x %*x %*x %x %15s",
                       &destination_prefix, &source_prefix, raw, &metric, &flags, name) != 6 ||
                destination_prefix || source_prefix || !(flags & RTF_UP) || (flags & RTF_REJECT) ||
                strlen(raw) != 32)
                continue;
            struct in6_addr address;
            for (size_t i = 0; i < sizeof(address.s6_addr); i++) {
                char byte[] = {raw[2 * i], raw[2 * i + 1], '\0'};
                address.s6_addr[i] = (uint8_t)strtoul(byte, NULL, 16);
            }
            if (!IN6_IS_ADDR_UNSPECIFIED(&address) && !IN6_IS_ADDR_LINKLOCAL(&address))
                inet_ntop(family, &address, gateway, sizeof(gateway));
        }
        for (size_t i = 0; i < COUNT(interfaces); i++) {
            if (!is(name, interfaces[i]))
                continue;
            routes[count] = (struct default_route){.metric = metric, .link = i};
            strcpy(routes[count++].gateway, gateway);
            break;
        }
    }
    fclose(file);
    qsort(routes, count, sizeof(routes[0]), compare_routes);
    return count;
}

static void network_addresses(const struct daemon *daemon, struct link links[], Json *network)
{
    const char *primary = NULL;
    char gateways[1024] = "";
    struct default_route routes[32];
    const int families[] = {AF_INET, AF_INET6};
    for (size_t f = 0; f < COUNT(families); f++) {
        size_t count = read_routes(daemon, families[f], routes, COUNT(routes));
        for (size_t i = 0; i < count; i++) {
            struct link *link = &links[routes[i].link];
            if (!primary && link->up)
                primary = string_value(json_object_array_get_idx(f ? link->v6 : link->v4, 0));
            if (routes[i].link == WLAN && routes[i].gateway[0]) {
                size_t length = strlen(gateways);
                snprintf(gateways + length, sizeof(gateways) - length,
                         "%s%s", length ? ", " : "", routes[i].gateway);
            }
        }
    }
    for (size_t f = 0; !primary && f < COUNT(families); f++)
        for (size_t i = 0; !primary && i < COUNT(interfaces); i++)
            if (links[i].up)
                primary = string_value(json_object_array_get_idx(f ? links[i].v6 : links[i].v4, 0));

    json_object_object_add(network, "primary", str(primary));
    json_object_object_add(network, "gateway", str(*gateways ? gateways : NULL));
}

struct wifi_sample {
    char ssid[33];
    bool have_rssi;
    int rssi;
    int stations;
};

static int wifi_message(struct nl_msg *message, void *data)
{
    struct wifi_sample *sample = data;
    struct nlattr *attributes[NL80211_ATTR_MAX + 1] = {0};
    if (genlmsg_parse(nlmsg_hdr(message), 0, attributes, NL80211_ATTR_MAX, NULL) < 0)
        return NL_SKIP;
    if (attributes[NL80211_ATTR_SSID]) {
        struct nlattr *ssid = attributes[NL80211_ATTR_SSID];
        // SSIDs are bytes. Preserve UTF-8 and replace bytes that cannot appear in JSON text.
        const char *bytes = nla_data(ssid);
        size_t length = (size_t)nla_len(ssid);
        if (length < sizeof(sample->ssid)) {
            for (size_t i = 0; i < length;) {
                mbstate_t state = {0};
                size_t count = mbrlen(bytes + i, length - i, &state);
                if (count == 0 || count > length - i) {
                    sample->ssid[i++] = '?';
                } else {
                    memcpy(sample->ssid + i, bytes + i, count);
                    i += count;
                }
            }
        }
    }
    if (attributes[NL80211_ATTR_STA_INFO]) {
        struct nlattr *fields[NL80211_STA_INFO_MAX + 1] = {0};
        sample->stations++;
        if (nla_parse_nested(fields, NL80211_STA_INFO_MAX,
                             attributes[NL80211_ATTR_STA_INFO], NULL) >= 0) {
            struct nlattr *sig = fields[NL80211_STA_INFO_SIGNAL];
            if (!sig || nla_len(sig) != 1)
                sig = fields[NL80211_STA_INFO_SIGNAL_AVG];
            if (sig && nla_len(sig) == 1) {
                sample->have_rssi = true;
                sample->rssi = (int8_t)nla_get_u8(sig);
            }
        }
    }
    return NL_OK;
}

static int wifi_error_cb(struct sockaddr_nl *nla, struct nlmsgerr *err, void *arg)
{
    (void)nla;
    *(int *)arg = err->error;
    return NL_STOP;
}

static int wifi_finish_cb(struct nl_msg *msg, void *arg)
{
    (void)msg;
    *(int *)arg = 0;
    return NL_SKIP;
}

static int wifi_ack_cb(struct nl_msg *msg, void *arg)
{
    (void)msg;
    *(int *)arg = 0;
    return NL_STOP;
}

static bool wifi_query(struct nl_sock *socket, int family, int command,
                       unsigned int index, struct wifi_sample *sample)
{
    if (!index)
        return false;
    struct nl_msg *message = nlmsg_alloc();
    struct nl_cb *cb = nl_cb_alloc(NL_CB_DEFAULT);
    if (!message || !cb) {
        nlmsg_free(message);
        nl_cb_put(cb);
        return false;
    }
    int flags = command == NL80211_CMD_GET_STATION ? NLM_F_DUMP : 0;
    int err = 1;
    nl_cb_err(cb, NL_CB_CUSTOM, wifi_error_cb, &err);
    nl_cb_set(cb, NL_CB_FINISH, NL_CB_CUSTOM, wifi_finish_cb, &err);
    nl_cb_set(cb, NL_CB_ACK, NL_CB_CUSTOM, wifi_ack_cb, &err);
    nl_cb_set(cb, NL_CB_VALID, NL_CB_CUSTOM, wifi_message, sample);
    if (genlmsg_put(message, NL_AUTO_PORT, NL_AUTO_SEQ, family, 0, flags, command, 0) &&
        nla_put_u32(message, NL80211_ATTR_IFINDEX, index) == 0 &&
        nl_send_auto(socket, message) >= 0) {
        while (err > 0) {
            int rc = nl_recvmsgs(socket, cb);
            if (rc < 0) {
                err = rc;
                break;
            }
        }
    } else {
        err = -1;
    }
    nl_cb_put(cb);
    nlmsg_free(message);
    return err == 0;
}

static void collect_wifi(const struct daemon *daemon, Json *network)
{
    struct wifi_sample wlan = {0}, ap = {0};
    bool count = false;
    unsigned int wifi_index = daemon->live ? if_nametoindex("wlan0") : 0;
    unsigned int ap_index = daemon->live ? if_nametoindex("ap0") : 0;
    if (wifi_index || ap_index) {
        struct nl_sock *socket = nl_socket_alloc();
        if (socket && genl_connect(socket) == 0) {
            socket_timeout(socket);
            int family = genl_ctrl_resolve(socket, "nl80211");
            if (family >= 0) {
                wifi_query(socket, family, NL80211_CMD_GET_INTERFACE, wifi_index, &wlan);
                wifi_query(socket, family, NL80211_CMD_GET_STATION, wifi_index, &wlan);
                count = wifi_query(socket, family, NL80211_CMD_GET_STATION, ap_index, &ap);
            }
        }
        nl_socket_free(socket);
    }
    json_object_object_add(network, "ssid", str(wlan.ssid[0] ? wlan.ssid : NULL));
    json_object_object_add(network, "rssi", wlan.have_rssi ? json_object_new_int(wlan.rssi) : NULL);
    json_object_object_add(network, "clients", count ? json_object_new_int(ap.stations) : NULL);
}

static const char *usb_mode(const char *value)
{
    if (is(value, "rndis"))
        return "rndis";
    if (is(value, "ncm"))
        return "ncm";
    return NULL;
}

static Json *usb_sample(const struct daemon *daemon)
{
    Json *usb = json_object_new_object();
    char path[PATH_MAX], buffer[128];
    static const char *const gadgets[] = {"g1", "walleye"};
    static const char *const modes[] = {"rndis", "ncm"};
    const char *active = NULL, *udc = NULL;
    for (size_t i = 0; i < COUNT(gadgets); i++) {
        snprintf(path, sizeof(path), "/sys/kernel/config/usb_gadget/%s/UDC", gadgets[i]);
        udc = read_text(daemon, path, buffer, sizeof(buffer));
        if (!udc)
            continue;
        for (size_t m = 0; m < COUNT(modes); m++) {
            int length = snprintf(path, sizeof(path), "%s/sys/kernel/config/usb_gadget/%s/configs/c.1/%s.usb0",
                                  daemon->root, gadgets[i], modes[m]);
            struct stat info;
            if (length < (int)sizeof(path) && lstat(path, &info) == 0 && S_ISLNK(info.st_mode)) {
                if (active) {
                    active = NULL;
                    break;
                }
                active = modes[m];
            }
        }
        break;
    }
    json_object_object_add(usb, "active_mode", str(active));
    json_object_object_add(usb, "bound_udc", str(udc));
    const char *persisted = read_text(daemon, "/etc/pixel2/usb-gadget-mode", buffer, sizeof(buffer));
    json_object_object_add(usb, "persisted_mode", str(persisted ? usb_mode(persisted) : "rndis"));
    const char *net = read_text(daemon, "/etc/pixel2/usb-net-mode", buffer, sizeof(buffer));
    json_object_object_add(usb, "net_mode", str(net ? net : "auto"));
    Json *state = read_json(daemon, "/run/pixel2/usb-net-state.json");
    const char *const entries[] = {"effective_role", "lease_ip", "peer_ip"};
    for (size_t i = 0; i < COUNT(entries); i++)
        json_object_object_add(usb, entries[i], str(string_value(member(state, entries[i]))));
    json_object_put(state);
    return usb;
}

static Json *network_sample(const struct daemon *daemon, sd_bus *bus)
{
    struct link links[COUNT(interfaces)] = {0};
    Json *network = json_object_new_object();
    Json *wifi = json_object_new_array();
    bool available = collect_links(daemon, links, wifi);
    json_object_object_add(network, "wifi_ipv6", wifi);
    network_addresses(daemon, links, network);

    Json *all_links = json_object_new_object();
    int active = 0;
    for (size_t i = 0; i < COUNT(interfaces); i++) {
        Json *link = json_object_new_object();
        json_object_object_add(link, "up", json_object_new_boolean(links[i].up));
        json_object_object_add(link, "state", str(links[i].state));
        json_object_object_add(link, "v4", links[i].v4);
        json_object_object_add(link, "v6", links[i].v6);
        json_object_object_add(all_links, interfaces[i], link);
        active += links[i].up;
    }
    json_object_object_add(network, "interfaces", all_links);
    json_object_object_add(network, "active", available ? json_object_new_int(active) : NULL);
    collect_wifi(daemon, network);

    json_object_object_add(network, "usb", usb_sample(daemon));
    json_object_object_add(network, "slot", str(daemon->slot[0] ? daemon->slot : NULL));
    char hostname[HOST_NAME_MAX + 1], mdns[HOST_NAME_MAX + sizeof(".local")];
    char *host = read_text(daemon, "/etc/hostname", hostname, sizeof(hostname));
    if (!host && daemon->live && gethostname(hostname, sizeof(hostname)) == 0)
        host = hostname;
    if (host && *host)
        snprintf(mdns, sizeof(mdns), "%s%s", host, strchr(host, '.') ? "" : ".local");
    json_object_object_add(network, "mdns_host", str(host && *host ? mdns : NULL));

    const char *const names[] = {"cellular", "hotspot", "bluetooth"};
    Json *radios = json_object_new_object();
    for (size_t i = 0; i < COUNT(names); i++)
        json_object_object_add(radios, names[i], json_object_new_boolean(unit_active(bus, radio_units[i])));
    json_object_object_add(network, "radios", radios);

    bool connected[ENDPOINTS] = {0};
    Json *status = daemon->live ? endpoints(lxc_backend(bus), connected) : NULL;
    const char *core = string_value(member(status, "active_core"));
    json_object_object_add(network, "core", str(core));
    Json *services = json_object_new_object();
    json_object_object_add(services, "SSH :22", json_object_new_boolean(connected[SSH]));
    json_object_object_add(services, "Docker :8081", json_object_new_boolean(connected[DOCKER]));
    json_object_object_add(services, "LXC :8082", json_object_new_boolean(connected[LXC]));
    json_object_object_add(services, "WebUI :9091", json_object_new_boolean(status != NULL));
    json_object_object_add(services, "Proxy :9090", is(core, "mihomo") || is(core, "sing-box") ?
                           json_object_new_boolean(connected[PROXY]) : NULL);
    json_object_object_add(network, "services", services);
    json_object_put(status);
    return network;
}

static glob_t find_paths(const struct daemon *daemon, const char *pattern)
{
    char path[PATH_MAX];
    glob_t result = {0};
    if (snprintf(path, sizeof(path), "%s%s", daemon->root, pattern) < (int)sizeof(path))
        glob(path, 0, NULL, &result);
    return result;
}

static const char *charge_mode(const struct daemon *daemon, const char *online)
{
    char buffer[64];
    const char *value = read_text(daemon, "/etc/pixel2/charge-mode", buffer, sizeof(buffer));
    const char *persistent = NULL;
    static const char *const modes[] = {"server-guard", "daily-85", "bypass"};
    for (size_t i = 0; i < COUNT(modes); i++)
        if (is(value, modes[i]))
            persistent = modes[i];
    if (!value)
        persistent = "server-guard";

    Json *travel = read_json(daemon, "/run/pixel2/charge-mode.json");
    if (!travel)
        return persistent;
    Json *seen = member(travel, "seen_online"), *expiry = member(travel, "expires_boottime");
    struct timespec now = clock_now(CLOCK_BOOTTIME);
    double uptime = daemon->live ? now.tv_sec + now.tv_nsec / 1e9 : read_number(daemon, "/proc/uptime");
    bool active = expiry && json_object_get_double(expiry) > uptime &&
                  (is(online, "1") || (is(online, "0") && !json_object_get_boolean(seen)));
    json_object_put(travel);
    return active ? "travel-100" : persistent;
}

static double hottest_cpu(const struct daemon *daemon)
{
    glob_t zones = find_paths(daemon, "/sys/class/thermal/thermal_zone*");
    double hottest = NAN;
    size_t root_length = strlen(daemon->root);
    for (size_t i = 0; i < zones.gl_pathc; i++) {
        const char *zone = zones.gl_pathv[i] + root_length;
        char path[PATH_MAX], buffer[64];
        if (snprintf(path, sizeof(path), "%s/type", zone) >= (int)sizeof(path))
            continue;
        const char *type = read_text(daemon, path, buffer, sizeof(buffer));
        if (!type || strlen(type) != strlen("cpu0-thermal") || strncmp(type, "cpu", 3) ||
            type[3] < '0' || type[3] > '7' || strcmp(type + 4, "-thermal"))
            continue;
        if (snprintf(path, sizeof(path), "%s/temp", zone) < (int)sizeof(path))
            hottest = fmax(hottest, read_number(daemon, path) / 1000);
    }
    globfree(&zones);
    return hottest;
}

static Json *power_sample(const struct daemon *daemon, sd_bus *bus)
{
    char online_buffer[32], status_buffer[64], behaviour_buffer[64];
    const char *online = read_text(daemon, CHARGER "online", online_buffer, sizeof(online_buffer));
    const char *status = read_text(daemon, CHARGER "status", status_buffer, sizeof(status_buffer));
    const char *behaviour = read_text(daemon, CHARGER "charge_behaviour", behaviour_buffer, sizeof(behaviour_buffer));
    bool inhibited = behaviour && (strstr(behaviour, "[inhibit-charge]") || is(behaviour, "inhibit-charge"));
    const char *selected = charge_mode(daemon, online);
    const char *mode = status, *ups = NULL;
    double battery_v = read_number(daemon, BMS "voltage_now") / 1e6;
    double battery_w = battery_v * read_number(daemon, BMS "current_now") / 1e6;
    double usb_v = read_number(daemon, CHARGER "voltage_now") / 1e6;
    double usb_i = read_number(daemon, CHARGER "current_now") / 1e6;
    double charge_w = isfinite(battery_w) ? fmax(0, -battery_w) : NAN;
    double input_w = NAN;

    if (is(online, "0")) {
        mode = "Discharging";
        ups = "On battery";
        input_w = 0;
        charge_w = 0;
    } else if (is(online, "1")) {
        input_w = usb_v * usb_i;
        if (isfinite(battery_v))
            ups = unit_active(bus, "pixel2-ups-guard.service") ? "Guard armed" : "Guard inactive";
        if (inhibited && selected)
            mode = is(selected, "bypass") ? "Bypass" : "Auto · Hold";
    }
    if (inhibited)
        charge_w = 0;
    double system_w = input_w + battery_w;
    glob_t sensors = find_paths(daemon, "/sys/bus/iio/devices/iio:device*/in_temp*back_therm_input");
    double skin = sensors.gl_pathc ?
        read_number(daemon, sensors.gl_pathv[0] + strlen(daemon->root)) / 1000 : NAN;
    globfree(&sensors);

    Json *power = json_object_new_object();
    json_object_object_add(power, "mode", str(mode));
    json_object_object_add(power, "selected", str(selected));
    json_object_object_add(power, "capacity", num(read_number(daemon, BMS "capacity")));
    json_object_object_add(power, "usb_v", num(usb_v));
    json_object_object_add(power, "usb_i", num(usb_i));
    json_object_object_add(power, "battery_v", num(battery_v));
    json_object_object_add(power, "charge_w", num(charge_w));
    json_object_object_add(power, "system_w", num(system_w >= 0 ? system_w : NAN));
    json_object_object_add(power, "ups", str(ups));
    json_object_object_add(power, "cpu_c", num(hottest_cpu(daemon)));
    json_object_object_add(power, "battery_c", num(read_number(daemon, BMS "temp") / 10));
    json_object_object_add(power, "skin_c", num(skin));
    return power;
}

static Json *cpu_usage(struct daemon *daemon)
{
    char buffer[512];
    const char *line = read_text(daemon, "/proc/stat", buffer, sizeof(buffer));
    unsigned long long ticks[8];
    if (!line || sscanf(line, "cpu %llu %llu %llu %llu %llu %llu %llu %llu",
                        &ticks[0], &ticks[1], &ticks[2], &ticks[3], &ticks[4],
                        &ticks[5], &ticks[6], &ticks[7]) != 8)
        return NULL;
    uint64_t total = 0, idle = ticks[3] + ticks[4];
    for (size_t i = 0; i < COUNT(ticks); i++)
        total += ticks[i];
    double usage = NAN;
    if (daemon->previous_cpu && total > daemon->total_ticks) {
        double idle_delta = (double)idle - (double)daemon->idle_ticks;
        usage = 100 * (1 - idle_delta / (double)(total - daemon->total_ticks));
    }
    daemon->previous_cpu = true;
    daemon->total_ticks = total;
    daemon->idle_ticks = idle;
    return num(usage);
}

static Json *pair(Json *a, Json *b)
{
    Json *array = json_object_new_array();
    json_object_array_add(array, a);
    json_object_array_add(array, b);
    return array;
}

static Json *frequency(const struct daemon *daemon)
{
    glob_t frequencies = find_paths(daemon, "/sys/devices/system/cpu/cpufreq/policy*/scaling_cur_freq");
    double minimum = NAN, maximum = NAN;
    for (size_t i = 0; i < frequencies.gl_pathc; i++) {
        double value = read_number(daemon, frequencies.gl_pathv[i] + strlen(daemon->root));
        minimum = fmin(minimum, value);
        maximum = fmax(maximum, value);
    }
    globfree(&frequencies);
    return isfinite(minimum) ? pair(num(minimum / 1000), num(maximum / 1000)) : NULL;
}

static Json *memory(const struct daemon *daemon)
{
    FILE *file = open_root(daemon, "/proc/meminfo", "re");
    if (!file)
        return NULL;
    char line[128];
    long long total = -1, available = -1;
    while ((total < 0 || available < 0) && fgets(line, sizeof(line), file)) {
        if (sscanf(line, "MemTotal: %lld kB", &total) == 1)
            continue;
        sscanf(line, "MemAvailable: %lld kB", &available);
    }
    fclose(file);
    if (total < 0 || available < 0)
        return NULL;
    return pair(json_object_new_int64((total - available) * 1024), json_object_new_int64(total * 1024));
}

static Json *disk(const struct daemon *daemon, const char *mount)
{
    char path[PATH_MAX];
    if (snprintf(path, sizeof(path), "%s%s", daemon->root, mount) >= (int)sizeof(path))
        return NULL;
    struct statvfs fs;
    if (statvfs(path, &fs) < 0)
        return NULL;
    if (is(mount, BACKING)) {
        struct statx backing, parent;
        char run[PATH_MAX];
        if (snprintf(run, sizeof(run), "%s/run", daemon->root) >= (int)sizeof(run) ||
            statx(AT_FDCWD, path, 0, STATX_MNT_ID, &backing) < 0 ||
            statx(AT_FDCWD, run, 0, STATX_MNT_ID, &parent) < 0 ||
            backing.stx_mnt_id == parent.stx_mnt_id)
            return NULL;
    }
    uint64_t used = (fs.f_blocks - fs.f_bfree) * (uint64_t)fs.f_frsize;
    uint64_t free_bytes = fs.f_bavail * (uint64_t)fs.f_frsize;
    Json *entry = json_object_new_object();
    json_object_object_add(entry, "used", json_object_new_uint64(used));
    json_object_object_add(entry, "free", json_object_new_uint64(free_bytes));
    json_object_object_add(entry, "warning", json_object_new_boolean(
        used + free_bytes && (double)used / ((double)used + (double)free_bytes) >= 0.85));
    return entry;
}

static Json *compute_sample(struct daemon *daemon, sd_bus *bus)
{
    double uptime = read_number(daemon, "/proc/uptime");
    double heartbeat = read_number(daemon, "/run/pixel2/watchdog-heartbeat");
    double age = uptime - heartbeat;
    char state_buffer[64];
    const char *state = read_text(daemon, WATCHDOG "state", state_buffer, sizeof(state_buffer));
    bool watchdog = is(state, "active") && read_number(daemon, WATCHDOG "timeout") == 30 &&
                    age >= 0 && age < 90 &&
                    (!daemon->live || unit_active(bus, "pixel2-health.service"));
    double size = read_number(daemon, "/sys/block/zram0/disksize");
    double compressed = read_number(daemon, "/sys/block/zram0/mm_stat");

    Json *compute = json_object_new_object();
    json_object_object_add(compute, "cpu", cpu_usage(daemon));
    json_object_object_add(compute, "freq", frequency(daemon));
    json_object_object_add(compute, "ram", memory(daemon));
    json_object_object_add(compute, "zram", size > 0 && isfinite(compressed) ?
                           pair(json_object_new_int64((int64_t)compressed), json_object_new_int64((int64_t)size)) : NULL);
    json_object_object_add(compute, "uptime", uptime >= 0 ? json_object_new_int64((int64_t)uptime) : NULL);
    json_object_object_add(compute, "watchdog", state && *state ? json_object_new_boolean(watchdog) : NULL);
    Json *disks = json_object_new_object();
    json_object_object_add(disks, "/", disk(daemon, "/"));
    json_object_object_add(disks, BACKING, disk(daemon, BACKING));
    json_object_object_add(compute, "disks", disks);
    return compute;
}

static Json *sample(struct daemon *daemon)
{
    sd_bus *bus = daemon->live ? open_bus() : NULL;
    Json *result = json_object_new_object();
    double maximum = read_number(daemon, PANEL "max_brightness");
    double brightness = read_number(daemon, PANEL "brightness");
    json_object_object_add(result, "brightness", num(maximum > 0 ? 100 * brightness / maximum : NAN));
    json_object_object_add(result, "network", network_sample(daemon, bus));
    json_object_object_add(result, "power", power_sample(daemon, bus));
    json_object_object_add(result, "compute", compute_sample(daemon, bus));
    sd_bus_unref(bus);
    return result;
}

static bool set_brightness(const struct daemon *daemon, int64_t percentage)
{
    double maximum = read_number(daemon, PANEL "max_brightness");
    if (!(maximum > 0 && maximum <= INT_MAX))
        return false;
    FILE *file = open_root(daemon, PANEL "brightness", "we");
    if (!file)
        return false;
    bool written = fprintf(file, "%ld\n", lround((double)percentage * maximum / 100)) > 0;
    return fclose(file) == 0 && written;
}

static bool run_action(char *args[])
{
    pid_t pid;
    int result = posix_spawn(&pid, args[0], NULL, NULL, args, environ);
    if (result) {
        fprintf(stderr, "%s: %s\n", args[0], strerror(result));
        return false;
    }
    return wait_child(pid);
}

struct unit_job {
    const char *unit;
    const char *path;
    bool done;
    bool success;
};

static int job_removed(sd_bus_message *message, void *data, sd_bus_error *error)
{
    (void)error;
    struct unit_job *job = data;
    uint32_t id;
    const char *path, *unit, *result;
    if (sd_bus_message_read(message, "uoss", &id, &path, &unit, &result) > 0 &&
        is(unit, job->unit) && is(path, job->path)) {
        job->done = true;
        job->success = is(result, "done");
    }
    return 0;
}

static bool radio_action(const char *unit, bool enable)
{
    sd_bus *bus = open_bus();
    if (!bus)
        return false;

    struct unit_job job = {.unit = unit};
    sd_bus_message *reply = NULL;
    sd_bus_slot *signals = NULL;
    if (sd_bus_match_signal(bus, &signals, SYSTEMD, SYSTEMD_PATH, MANAGER,
                            "JobRemoved", job_removed, &job) >= 0 &&
        sd_bus_call_method(bus, SYSTEMD, SYSTEMD_PATH, MANAGER, "Subscribe",
                           NULL, NULL, "") >= 0 &&
        sd_bus_call_method(bus, SYSTEMD, SYSTEMD_PATH, MANAGER,
                           enable ? "StartUnit" : "StopUnit", NULL, &reply, "ss", unit, "replace") >= 0 &&
        sd_bus_message_read(reply, "o", &job.path) > 0) {
        int64_t deadline = monotonic_ms() + 15000;
        while (!job.done) {
            int result = sd_bus_process(bus, NULL);
            int64_t remaining = deadline - monotonic_ms();
            if (result < 0 || remaining <= 0 ||
                (!result && sd_bus_wait(bus, (uint64_t)remaining * 1000) < 0))
                break;
        }
    }
    sd_bus_slot_unref(signals);
    sd_bus_message_unref(reply);
    sd_bus_unref(bus);
    return job.success;
}

static bool power_action(const char *method)
{
    sd_bus *bus = open_bus();
    bool success = bus && sd_bus_call_method(bus, LOGIN, LOGIN_PATH, LOGIN ".Manager",
                                             method, NULL, NULL, "b", 0) >= 0;
    sd_bus_unref(bus);
    return success;
}

enum action_result { INVALID_ACTION, ACTION_FAILED, ACTION_OK };

static enum action_result perform(const struct daemon *daemon, const char *action, Json *value)
{
    const char *mode = string_value(value);
    bool boolean = json_object_is_type(value, json_type_boolean);
    bool enable = boolean && json_object_get_boolean(value);
    bool success;

    if (is(action, "brightness") && json_object_is_type(value, json_type_int)) {
        int64_t percent = json_object_get_int64(value);
        if (percent < 5 || percent > 100)
            return INVALID_ACTION;
        success = set_brightness(daemon, percent);
    } else if (is(action, "charging") && boolean) {
        char *args[] = {"/usr/bin/pixel2-charge-mode", "set", enable ? "server-guard" : "on-hold", NULL};
        success = daemon->live && run_action(args);
    } else if (is(action, "usb") && usb_mode(mode)) {
        char *args[] = {"/usr/bin/pixel2-usb-gadget-mode", "set", (char *)mode, NULL};
        success = daemon->live && run_action(args);
    } else if (is(action, "usb_net") && (is(mode, "auto") || is(mode, "direct") || is(mode, "uplink"))) {
        char *args[] = {"/usr/bin/pixel2-usb-net", "set", (char *)mode, NULL};
        success = daemon->live && run_action(args);
    } else if (is(action, "hotspot") && boolean) {
        char *args[] = {"/usr/sbin/pixel2-hotspot-ctl", enable ? "start" : "stop",
                        enable ? "--require-5ghz" : NULL, NULL};
        success = daemon->live && run_action(args);
    } else if ((is(action, "cellular") || is(action, "bluetooth")) && boolean) {
        success = daemon->live && radio_action(radio_units[is(action, "cellular") ? 0 : 2], enable);
    } else if ((is(action, "reboot") || is(action, "poweroff")) && !value) {
        success = daemon->live && power_action(is(action, "reboot") ? "Reboot" : "PowerOff");
    } else {
        return INVALID_ACTION;
    }
    return success ? ACTION_OK : ACTION_FAILED;
}

static Json *dispatch(struct daemon *daemon, Json *request)
{
    const char *op = string_value(member(request, "op"));
    const char *error = "invalid request";
    if (is(op, "sample")) {
        error = NULL;
    } else if (is(op, "action")) {
        const char *action = string_value(member(request, "action"));
        switch (perform(daemon, action, member(request, "value"))) {
        case INVALID_ACTION:
            error = "invalid action";
            break;
        case ACTION_FAILED:
            error = "action failed";
            break;
        case ACTION_OK:
            error = NULL;
            break;
        }
    }
    Json *reply = json_object_new_object();
    json_object_object_add(reply, "ok", json_object_new_boolean(!error));
    if (error)
        json_object_object_add(reply, "error", str(error));
    else
        json_object_object_add(reply, "sample", sample(daemon));
    return reply;
}

static Json *read_request(int fd)
{
    char buffer[4096];
    size_t length = 0;
    int64_t deadline = monotonic_ms() + 1000;
    struct pollfd client = {.fd = fd, .events = POLLIN};
    while (length < sizeof(buffer) && poll_until(&client, 1, deadline) > 0) {
        ssize_t bytes = recv(fd, buffer + length, sizeof(buffer) - length, 0);
        if (bytes < 0 && (errno == EINTR || errno == EAGAIN))
            continue;
        if (bytes <= 0)
            break;
        const char *newline = memchr(buffer + length, '\n', (size_t)bytes);
        if (newline)
            return parse_object(buffer, (size_t)(newline - buffer));
        length += (size_t)bytes;
    }
    return NULL;
}

static void send_reply(int fd, Json *reply)
{
    size_t length;
    const char *json = json_object_to_json_string_length(reply, JSON_C_TO_STRING_PLAIN | JSON_C_TO_STRING_NOSLASHESCAPE, &length);
    // json-c's terminating byte is replaced by a newline for the transport.
    char *line = malloc(length + 1);
    if (!line)
        return;
    memcpy(line, json, length);
    line[length++] = '\n';
    size_t sent = 0;
    int64_t deadline = monotonic_ms() + 1000;
    struct pollfd client = {.fd = fd, .events = POLLOUT};
    while (sent < length && poll_until(&client, 1, deadline) > 0) {
        ssize_t bytes = send(fd, line + sent, length - sent, MSG_NOSIGNAL);
        if (bytes < 0 && (errno == EINTR || errno == EAGAIN))
            continue;
        if (bytes <= 0)
            break;
        sent += (size_t)bytes;
    }
    free(line);
}

static void serve(struct daemon *daemon, int listener, uid_t mobile_uid)
{
    struct pollfd waiting = {.fd = listener, .events = POLLIN};
    for (;;) {
        if (poll(&waiting, 1, -1) < 0) {
            if (errno == EINTR)
                continue;
            perror("poll listener");
            return;
        }
        int client = accept4(listener, NULL, NULL, SOCK_NONBLOCK | SOCK_CLOEXEC);
        if (client < 0) {
            if (errno == EINTR || errno == EAGAIN)
                continue;
            perror("accept client");
            return;
        }
        struct ucred peer;
        socklen_t size = sizeof(peer);
        if (getsockopt(client, SOL_SOCKET, SO_PEERCRED, &peer, &size) == 0 &&
            size == sizeof(peer) && (peer.uid == 0 || peer.uid == mobile_uid)) {
            Json *request = read_request(client);
            Json *reply = dispatch(daemon, request);
            send_reply(client, reply);
            json_object_put(reply);
            json_object_put(request);
        }
        close(client);
    }
}

static int make_listener(const char *path)
{
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    if (strlen(path) >= sizeof(address.sun_path)) {
        errno = ENAMETOOLONG;
        return -1;
    }
    strcpy(address.sun_path, path);
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0)
        return -1;
    if (bind(fd, (struct sockaddr *)&address, sizeof(address)) < 0) {
        int error = errno;
        close(fd);
        errno = error;
        return -1;
    }
    if (chmod(path, 0666) < 0 || listen(fd, 16) < 0) {
        int error = errno;
        close(fd);
        unlink(path);
        errno = error;
        return -1;
    }
    return fd;
}

int main(int argc, char *argv[])
{
    struct passwd *mobile = getpwnam("mobile");
    uid_t mobile_uid = mobile ? mobile->pw_uid : 10000;
    const char *root = "/", *socket_path = getenv("PIXEL2_CC_SOCKET");
    if (!socket_path || !*socket_path)
        socket_path = SOCKET_PATH;
    setlocale(LC_CTYPE, "C.UTF-8");

    for (int i = 1; i < argc; i++) {
        if (is(argv[i], "--socket") && i + 1 < argc) {
            socket_path = argv[++i];
        } else if (is(argv[i], "--root") && i + 1 < argc) {
            root = argv[++i];
        } else if (is(argv[i], "--allow-uid") && i + 1 < argc) {
            const char *arg = argv[++i];
            char *end;
            errno = 0;
            unsigned long value = strtoul(arg, &end, 10);
            if (!isdigit((unsigned char)arg[0]) || *end || errno || value >= (uid_t)-1) {
                fprintf(stderr, "Invalid UID: %s\n", arg);
                return EXIT_FAILURE;
            }
            mobile_uid = (uid_t)value;
        } else {
            fprintf(stderr, "Usage: %s [--socket PATH] [--root DIR] [--allow-uid UID]\n", argv[0]);
            return EXIT_FAILURE;
        }
    }

    struct daemon daemon = {0};
    if (!realpath(root, daemon.root)) {
        perror(root);
        return EXIT_FAILURE;
    }
    daemon.live = is(daemon.root, "/");
    if (daemon.live) {
        daemon.root[0] = '\0';
        read_slot(&daemon);
    }
    int listener = make_listener(socket_path);
    if (listener < 0) {
        perror(socket_path);
        return EXIT_FAILURE;
    }
    serve(&daemon, listener, mobile_uid);
    close(listener);
    unlink(socket_path);
    return EXIT_FAILURE;
}
