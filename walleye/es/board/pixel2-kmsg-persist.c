// SPDX-License-Identifier: MIT
/*
 * Independent /dev/kmsg reader with bounded files and explicit data sync.
 * This is a userspace recorder, not a panic-context storage backend. A hung
 * scheduler or storage controller can prevent the next record or sync.
 */
#define _POSIX_C_SOURCE 200809L
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/signalfd.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define MAX_RECORD 65536U
#define FILE_BYTES (2U * 1024U * 1024U)
#define FILE_COUNT 5
#define SYNC_MS 2000U
#define URGENT_SYNC_MS 1000U
#define FRAME_PREFIX "# pixel2-kmsg-frame v=1 boot_id="
#define FRAME_END "# pixel2-kmsg-end v=1"
#define FRAME_LINE 256U

struct recorder {
    int directory;
    int output;
    size_t size;
    size_t limit;
    bool dirty;
    bool urgent;
    bool have_sequence;
    bool incomplete_prior_tail;
    uint64_t sequence;
    uint64_t last_sync_ms;
    char boot_id[37];
};

static int fail(const char *operation)
{
    int error = errno;
    fprintf(stderr, "pixel2-kmsg-persist: %s: %s (errno=%d)\n",
            operation, strerror(error), error);
    return -1;
}

static uint64_t now_ms(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now))
        return 0;
    return (uint64_t)now.tv_sec * 1000 + (uint64_t)now.tv_nsec / 1000000;
}

static int write_all(int fd, const char *data, size_t length)
{
    while (length) {
        ssize_t count = write(fd, data, length);
        if (count < 0 && errno == EINTR)
            continue;
        if (count <= 0) {
            if (!count)
                errno = EIO;
            return -1;
        }
        data += count;
        length -= (size_t)count;
    }
    return 0;
}

static void log_name(char name[32], int index)
{
    if (index)
        snprintf(name, 32, "kmsg.log.%d", index);
    else
        snprintf(name, 32, "kmsg.log");
}

static int sync_output(struct recorder *r)
{
    if (!r->dirty)
        return 0;
    if (fdatasync(r->output))
        return fail("fdatasync kernel log");
    r->last_sync_ms = now_ms();
    if (!r->last_sync_ms) {
        errno = EIO;
        return fail("read monotonic clock after sync");
    }
    r->dirty = false;
    r->urgent = false;
    return 0;
}

static int check_regular(int fd, size_t limit)
{
    struct stat st;
    if (fstat(fd, &st))
        return -1;
    if (!S_ISREG(st.st_mode) || st.st_nlink != 1 || st.st_uid != geteuid() ||
        (st.st_mode & 0077) || st.st_size < 0 || (uint64_t)st.st_size > limit) {
        errno = EINVAL;
        return -1;
    }
    return 0;
}

static int rotate(struct recorder *r)
{
    char from[32], to[32];
    if (sync_output(r))
        return -1;
    if (close(r->output)) {
        r->output = -1;
        return fail("close log before rotation");
    }
    r->output = -1;
    log_name(to, FILE_COUNT - 1);
    if (unlinkat(r->directory, to, 0) && errno != ENOENT)
        return fail("remove oldest kernel log");
    for (int i = FILE_COUNT - 2; i >= 0; --i) {
        log_name(from, i);
        log_name(to, i + 1);
        if (renameat(r->directory, from, r->directory, to) && errno != ENOENT)
            return fail("rotate kernel log");
    }
    r->output = openat(r->directory, "kmsg.log",
                       O_RDWR | O_APPEND | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (r->output < 0)
        return fail("create rotated kernel log");
    r->size = 0;
    if (fsync(r->directory))
        return fail("fsync log directory after rotation");
    return 0;
}

static int append_entry(struct recorder *r, const char *data, size_t length)
{
    if (length > r->limit) {
        errno = EOVERFLOW;
        return fail("entry exceeds file size limit");
    }
    if (r->size + length > r->limit && rotate(r))
        return -1;
    if (write_all(r->output, data, length))
        return fail("write kernel log");
    r->size += length;
    r->dirty = true;
    return 0;
}

static int append_event(struct recorder *r, const char *kind,
                        uint64_t expected, uint64_t observed)
{
    char text[256];
    int size = snprintf(text, sizeof(text),
                        "# pixel2-kmsg boot_id=%s event=%s expected_seq=%" PRIu64
                        " observed_seq=%" PRIu64 " monotonic_ms=%" PRIu64 "\n",
                        r->boot_id, kind, expected, observed, now_ms());
    if (size < 0 || (size_t)size >= sizeof(text)) {
        errno = EOVERFLOW;
        return fail("format capture event");
    }
    return append_entry(r, text, (size_t)size);
}

static bool parse_record(const char *record, unsigned int *priority,
                         uint64_t *sequence, uint64_t *monotonic_us)
{
    const char *p = record;
    uint64_t values[3] = {0};
    const uint64_t limits[3] = {2047, UINT64_MAX - 1, UINT64_MAX};
    for (size_t i = 0; i < 3; ++i) {
        if (!isdigit((unsigned char)*p))
            return false;
        while (isdigit((unsigned char)*p)) {
            unsigned int digit = (unsigned char)*p++ - '0';
            if (values[i] > limits[i] / 10 ||
                (values[i] == limits[i] / 10 && digit > limits[i] % 10))
                return false;
            values[i] = values[i] * 10 + digit;
        }
        if (*p++ != ',')
            return false;
    }
    if (*p != '-' && *p != 'c')
        return false;
    ++p;
    if (*p != ';' && *p != ',')
        return false;
    const char *separator = strchr(p, ';');
    if (!separator || separator - record >= 128)
        return false;
    for (; p < separator; ++p) {
        if ((unsigned char)*p < 32 || (unsigned char)*p >= 127)
            return false;
    }
    *priority = (unsigned int)values[0];
    *sequence = values[1];
    *monotonic_us = values[2];
    return true;
}

static bool valid_boot_id(const char *id)
{
    if (strlen(id) != 36)
        return false;
    for (int i = 0; i < 36; ++i) {
        bool dash = i == 8 || i == 13 || i == 18 || i == 23;
        if (dash ? id[i] != '-' : !isxdigit((unsigned char)id[i]))
            return false;
    }
    return true;
}

static uint64_t record_checksum(const char *data, size_t length)
{
    uint64_t value = UINT64_C(14695981039346656037);
    for (size_t i = 0; i < length; ++i)
        value = (value ^ (unsigned char)data[i]) * UINT64_C(1099511628211);
    return value;
}

static int frame_header(char *line, size_t capacity, const char *boot_id,
                        size_t length, uint64_t checksum)
{
    return snprintf(line, capacity, FRAME_PREFIX "%s bytes=%zu fnv1a64=%016" PRIx64 "\n",
                    boot_id, length, checksum);
}

static int frame_end(char *line, size_t capacity, size_t length, uint64_t checksum)
{
    return snprintf(line, capacity, FRAME_END " bytes=%zu fnv1a64=%016" PRIx64 "\n",
                    length, checksum);
}

static bool parse_frame_header(const char *line, char boot_id[37],
                                size_t *length, uint64_t *checksum)
{
    const size_t prefix_length = sizeof(FRAME_PREFIX) - 1;
    if (strlen(line) < prefix_length + 36 || strncmp(line, FRAME_PREFIX, prefix_length))
        return false;
    memcpy(boot_id, line + prefix_length, 36);
    boot_id[36] = '\0';
    const char *p = line + prefix_length + 36;
    if (!valid_boot_id(boot_id) || strncmp(p, " bytes=", 7))
        return false;
    p += 7;
    char *end;
    errno = 0;
    unsigned long long size = strtoull(p, &end, 10);
    if (!isdigit((unsigned char)*p) || errno || end == p || !size || size > MAX_RECORD ||
        strncmp(end, " fnv1a64=", 9))
        return false;
    p = end + 9;
    if (strlen(p) != 17 || p[16] != '\n')
        return false;
    for (size_t i = 0; i < 16; ++i) {
        if (!isxdigit((unsigned char)p[i]))
            return false;
    }
    errno = 0;
    unsigned long long hash = strtoull(p, &end, 16);
    if (errno || end != p + 16)
        return false;
    *length = (size_t)size;
    *checksum = (uint64_t)hash;
    char canonical[FRAME_LINE];
    frame_header(canonical, sizeof(canonical), boot_id, *length, *checksum);
    return !strcmp(line, canonical);
}

/* A kmsg read can include SUBSYSTEM/DEVICE lines. Only a whole framed record,
 * including its checksum and matching end marker, may suppress replay. A
 * malformed tail is preserved, never joined to new output or used as a seq.
 */
static int find_resume_sequence(struct recorder *r)
{
    char name[32], line[FRAME_LINE], raw[MAX_RECORD + 1];
    for (int i = 0; i < FILE_COUNT; ++i) {
        log_name(name, i);
        int fd = openat(r->directory, name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
        if (fd < 0 && errno == ENOENT)
            continue;
        if (fd < 0)
            return fail("open retained log for resume");
        if (check_regular(fd, r->limit)) {
            close(fd);
            return fail("unexpected retained log type/owner/size");
        }
        FILE *stream = fdopen(fd, "r");
        if (!stream) {
            close(fd);
            return fail("read retained kernel log");
        }
        bool incomplete = false;
        while (fgets(line, sizeof(line), stream)) {
            size_t line_length = strlen(line), length;
            char boot_id[37], expected_end[FRAME_LINE];
            unsigned int priority;
            uint64_t sequence, monotonic_us, checksum;
            if (!line_length || line[line_length - 1] != '\n') {
                incomplete = true;
                break;
            }
            if (!strncmp(line, "# pixel2-kmsg boot_id=", sizeof("# pixel2-kmsg boot_id=") - 1))
                continue; /* Our single-line capture events have no resume seq. */
            if (!parse_frame_header(line, boot_id, &length, &checksum) ||
                fread(raw, 1, length, stream) != length) {
                incomplete = true;
                break;
            }
            raw[length] = '\0';
            frame_end(expected_end, sizeof(expected_end), length, checksum);
            if (!fgets(line, sizeof(line), stream) || strcmp(line, expected_end) ||
                raw[length - 1] != '\n' || memchr(raw, '\0', length) ||
                record_checksum(raw, length) != checksum ||
                !parse_record(raw, &priority, &sequence, &monotonic_us)) {
                incomplete = true;
                break;
            }
            if (strcmp(boot_id, r->boot_id))
                continue;
            if (!r->have_sequence || sequence > r->sequence) {
                r->sequence = sequence;
                r->have_sequence = true;
            }
        }
        if (incomplete) {
            if (i == 0)
                r->incomplete_prior_tail = true;
            fprintf(stderr, "pixel2-kmsg-persist: preserving incomplete/malformed tail in %s; not used for resume\n", name);
        }
        bool bad = ferror(stream);
        if (fclose(stream))
            bad = true;
        if (bad)
            return fail("scan retained kernel log");
    }
    return 0;
}

static int consume_record(struct recorder *r, const char *record, size_t length)
{
    char framed[MAX_RECORD + 2 * FRAME_LINE], end[FRAME_LINE];
    unsigned int priority;
    uint64_t sequence, monotonic_us;
    if (!length || length > MAX_RECORD || record[length - 1] != '\n' ||
        memchr(record, '\0', length) ||
        !parse_record(record, &priority, &sequence, &monotonic_us)) {
        errno = EBADMSG;
        return fail("malformed /dev/kmsg record");
    }
    if (r->have_sequence && sequence <= r->sequence)
        return 0; /* Already retained by this boot's earlier recorder instance. */
    uint64_t expected = r->have_sequence ? r->sequence + 1 : 0;
    if (sequence != expected) {
        if (append_event(r, r->have_sequence ? "sequence_gap" : "startup_history_gap",
                         expected, sequence))
            return -1;
        r->urgent = true;
    }
    uint64_t checksum = record_checksum(record, length);
    int prefix = frame_header(framed, sizeof(framed), r->boot_id, length, checksum);
    int suffix = frame_end(end, sizeof(end), length, checksum);
    if (prefix < 0 || suffix < 0 || (size_t)suffix >= sizeof(end) ||
        (size_t)prefix + length + (size_t)suffix > sizeof(framed)) {
        errno = EOVERFLOW;
        return fail("framed record exceeds capture limit");
    }
    memcpy(framed + prefix, record, length);
    memcpy(framed + prefix + length, end, (size_t)suffix);
    if (append_entry(r, framed, (size_t)prefix + length + (size_t)suffix))
        return -1;
    r->sequence = sequence;
    r->have_sequence = true;
    r->urgent |= (priority & 7) <= 3;
    return 0;
}

/* Called between every record and before poll, including under a log flood. */
static int sync_if_due(struct recorder *r)
{
    uint64_t now = now_ms();
    if (!now) {
        errno = EIO;
        return fail("read monotonic clock");
    }
    unsigned int interval = r->urgent ? URGENT_SYNC_MS : SYNC_MS;
    if (r->dirty && now - r->last_sync_ms >= interval)
        return sync_output(r);
    return 0;
}

static int termination_fd(void)
{
    sigset_t mask;
    sigemptyset(&mask);
    sigaddset(&mask, SIGTERM);
    sigaddset(&mask, SIGINT);
    if (sigprocmask(SIG_BLOCK, &mask, NULL))
        return fail("block termination signals");
    int fd = signalfd(-1, &mask, SFD_CLOEXEC | SFD_NONBLOCK);
    return fd < 0 ? fail("open termination descriptor") : fd;
}

static int record_messages(struct recorder *r, int input, int signals)
{
    struct pollfd pending[] = {{.fd = input, .events = POLLIN}, {.fd = signals, .events = POLLIN}};
    char record[MAX_RECORD + 1];
    for (;;) {
        if (sync_if_due(r))
            return -1;
        int timeout = -1;
        if (r->dirty) {
            uint64_t interval = r->urgent ? URGENT_SYNC_MS : SYNC_MS;
            uint64_t elapsed = now_ms() - r->last_sync_ms;
            timeout = elapsed >= interval ? 0 : (int)(interval - elapsed);
        }
        int ready = poll(pending, 2, timeout);
        if (ready < 0 && errno == EINTR)
            continue;
        if (ready < 0)
            return fail("poll log input and termination descriptor");
        if (pending[1].revents & POLLIN) {
            struct signalfd_siginfo signal;
            if (read(signals, &signal, sizeof(signal)) != sizeof(signal))
                return fail("read termination signal");
            if (append_event(r, "stop", r->have_sequence ? r->sequence + 1 : 0, signal.ssi_signo))
                return -1;
            return sync_output(r);
        }
        if (pending[1].revents || (pending[0].revents & (POLLHUP | POLLNVAL))) {
            errno = EIO;
            return fail("invalid recorder descriptor");
        }
        if (!ready)
            continue;
        for (int budget = 0; budget < 64; ++budget) {
            ssize_t length = read(input, record, MAX_RECORD);
            if (length < 0 && errno == EAGAIN)
                break;
            if (length < 0 && errno == EINTR)
                continue;
            if (length < 0 && errno == EPIPE) {
                if (append_event(r, "reader_overrun", r->have_sequence ? r->sequence + 1 : 0, 0))
                    return -1;
                r->urgent = true;
            } else {
                if (length <= 0) {
                    if (!length)
                        errno = EIO;
                    fail("read /dev/kmsg (record limit 64 KiB)");
                    return -1;
                }
                record[length] = '\0';
                if (consume_record(r, record, (size_t)length))
                    return -1;
            }
            if (sync_if_due(r))
                return -1;
        }
    }
}

static int read_identity(struct recorder *r)
{
    char identity[16], boot_id[40];
    int fd = open("/etc/pixel2-server", O_RDONLY | O_CLOEXEC);
    if (fd < 0)
        return fail("read server identity");
    ssize_t length = read(fd, identity, sizeof(identity));
    close(fd);
    if (!((length == 7 && !memcmp(identity, "walleye", 7)) ||
          (length == 8 && !memcmp(identity, "walleye\n", 8)))) {
        errno = EINVAL;
        return fail("require walleye server identity");
    }
    fd = open("/proc/sys/kernel/random/boot_id", O_RDONLY | O_CLOEXEC);
    if (fd < 0)
        return fail("open boot_id");
    length = read(fd, boot_id, sizeof(boot_id));
    close(fd);
    if (length != 37 || boot_id[36] != '\n') {
        errno = EINVAL;
        return fail("invalid boot_id length");
    }
    boot_id[36] = '\0';
    if (!valid_boot_id(boot_id)) {
        errno = EINVAL;
        return fail("invalid boot_id");
    }
    memcpy(r->boot_id, boot_id, 36);
    r->boot_id[36] = '\0';
    return 0;
}

int main(int argc, char **argv)
{
    const char *path = "/var/log/pixel2-kmsg";
    struct recorder r = {.directory = -1, .output = -1, .limit = FILE_BYTES};
    int input = -1, lock = -1, signals = -1, status = 1;
    struct stat st;
    if (argc == 2 && !strcmp(argv[1], "--help")) {
        puts("Usage: pixel2-kmsg-persist [--directory PATH]\n"
             "Five files of at most 2 MiB; dirty logs fdatasync every 2 seconds.\n"
             "Severe errors request sync no more than once per second.\n"
             "Raw records use length/checksum/end frames, including device attributes.\n"
             "User-space capture cannot guarantee panic-tail persistence.");
        return 0;
    }
    if (argc == 3 && !strcmp(argv[1], "--directory"))
        path = argv[2];
    else if (argc != 1) {
        fprintf(stderr, "Usage: %s [--directory PATH]\n", argv[0]);
        return 2;
    }
    umask(0077);
    if (read_identity(&r))
        return 1;
    input = open("/dev/kmsg", O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    if (input < 0 || lseek(input, 0, SEEK_SET) < 0) {
        fail("open/seek /dev/kmsg to oldest available record");
        goto done;
    }
    if (mkdir(path, 0700) && errno != EEXIST) {
        fail("create kernel log directory");
        goto done;
    }
    r.directory = open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (r.directory < 0 || fstat(r.directory, &st)) {
        fail("open kernel log directory");
        goto done;
    }
    if (st.st_uid != geteuid() || (st.st_mode & 0077)) {
        errno = EINVAL;
        fail("require private log directory owned by recorder uid");
        goto done;
    }
    /* Also persist the directory's own entry if mkdir created it above. */
    int parent = openat(r.directory, "..", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (parent < 0 || fsync(parent)) {
        fail("fsync parent of kernel log directory");
        if (parent >= 0)
            close(parent);
        goto done;
    }
    close(parent);
    lock = openat(r.directory, ".lock", O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (lock < 0 || check_regular(lock, 0) || flock(lock, LOCK_EX | LOCK_NB)) {
        fail("acquire singleton recorder lock");
        goto done;
    }
    if (find_resume_sequence(&r))
        goto done;
    r.output = openat(r.directory, "kmsg.log", O_RDWR | O_APPEND | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (r.output < 0 || check_regular(r.output, r.limit) || fstat(r.output, &st)) {
        fail("open bounded kernel log");
        goto done;
    }
    r.size = (size_t)st.st_size;
    if (r.incomplete_prior_tail &&
        (rotate(&r) || append_event(&r, "incomplete_prior_tail", 0, 0)))
        goto done;
    if (append_event(&r, "start", r.have_sequence ? r.sequence + 1 : 0, 0) ||
        sync_output(&r) || fsync(r.directory)) {
        fail("persist capture startup and directory");
        goto done;
    }
    signals = termination_fd();
    if (signals < 0)
        goto done;
    fprintf(stderr, "pixel2-kmsg-persist: started boot_id=%s; five bounded files; panic tail not guaranteed\n", r.boot_id);
    status = record_messages(&r, input, signals) == 0 ? 0 : 1;
done:
    if (signals >= 0)
        close(signals);
    if (r.output >= 0) {
        if (r.dirty && sync_output(&r))
            status = 1;
        if (close(r.output)) {
            fail("close kernel log");
            status = 1;
        }
    }
    if (lock >= 0)
        close(lock);
    if (r.directory >= 0)
        close(r.directory);
    if (input >= 0)
        close(input);
    return status;
}
