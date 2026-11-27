// SPDX-License-Identifier: GPL-2.0-only
#include <linux/atomic.h>
#include <linux/cpufreq.h>
#include <linux/input.h>
#include <linux/jiffies.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/of_address.h>
#include <linux/pm_qos.h>
#include <linux/spinlock.h>
#include <linux/suspend.h>
#include <linux/workqueue.h>

#define TOUCH_BOOST_MS 100
#define PROFILER_DEVICE "Pixel 2 gesture profiler"
#define PROFILER_VENDOR 0x5042
#define PROFILER_PRODUCT 0x0060
#define TOUCH_LATENCY_US 44
#define WALLEYE_TOUCH_I2C_BASE 0x0c179000
#define WALLEYE_TOUCH_I2C_ADDR 0x20

struct touch_policy {
	unsigned int cpu;
	unsigned int floor_khz;
	struct cpufreq_policy *policy;
	struct freq_qos_request request;
};

static struct touch_policy touch_policies[] = {
	{ .cpu = 0, .floor_khz = 1094400 },
	{ .cpu = 4, .floor_khz = 1132800 },
};

static DEFINE_MUTEX(qos_lock);
static struct pm_qos_request touch_latency_request;
static bool policies_enabled = true;
static bool floors_enabled;

static DEFINE_SPINLOCK(touch_lock);
static struct input_handle touch_handle;
static unsigned long touch_deadline;
static bool boosted;
static bool suspended;

static bool profile_virtual_touch;
module_param(profile_virtual_touch, bool, 0444);
MODULE_PARM_DESC(profile_virtual_touch, "Use the profiling touchscreen instead of the internal RMI device");

static unsigned int boost_ms = TOUCH_BOOST_MS;
module_param(boost_ms, uint, 0444);
MODULE_PARM_DESC(boost_ms, "CPU boost tail in ms (100 baseline or 50 trial)");

static atomic_long_t activations = ATOMIC_LONG_INIT(0);

static int touch_boost_get_activations(char *buffer, const struct kernel_param *kp)
{
	return sysfs_emit(buffer, "%ld\n", atomic_long_read(&activations));
}

static const struct kernel_param_ops touch_boost_activation_ops = {
	.get = touch_boost_get_activations,
};
module_param_cb(activations, &touch_boost_activation_ops, NULL, 0444);
MODULE_PARM_DESC(activations, "Number of inactive to active CPU QoS transitions");

static void touch_boost_set_qos(bool enable)
{
	struct touch_policy *domain;

	mutex_lock(&qos_lock);
	cpu_latency_qos_update_request(&touch_latency_request,
				       enable ? TOUCH_LATENCY_US : PM_QOS_DEFAULT_VALUE);
	floors_enabled = enable;
	for (domain = touch_policies; domain < touch_policies + ARRAY_SIZE(touch_policies);
	     domain++) {
		if (domain->policy)
			freq_qos_update_request(&domain->request,
				enable ? domain->floor_khz : FREQ_QOS_MIN_DEFAULT_VALUE);
	}
	mutex_unlock(&qos_lock);
}

static int touch_boost_add_policy(struct touch_policy *domain,
				  struct cpufreq_policy *policy)
{
	int ret;

	if (domain->policy)
		return 0;

	ret = freq_qos_add_request(&policy->constraints, &domain->request, FREQ_QOS_MIN,
				   floors_enabled ? domain->floor_khz : FREQ_QOS_MIN_DEFAULT_VALUE);
	if (ret < 0)
		return ret;

	domain->policy = policy;
	return 0;
}

static void touch_boost_remove_policy(struct touch_policy *domain)
{
	if (domain->policy) {
		freq_qos_remove_request(&domain->request);
		domain->policy = NULL;
	}
}

static int touch_boost_policy_notify(struct notifier_block *nb, unsigned long event, void *data)
{
	struct cpufreq_policy *policy = data;
	struct touch_policy *domain;
	int ret = 0;

	mutex_lock(&qos_lock);
	for (domain = touch_policies; domain < touch_policies + ARRAY_SIZE(touch_policies);
	     domain++) {
		if (event == CPUFREQ_REMOVE_POLICY && domain->policy == policy)
			touch_boost_remove_policy(domain);
		if (event == CPUFREQ_CREATE_POLICY && policies_enabled &&
		    cpumask_test_cpu(domain->cpu, policy->related_cpus)) {
			ret = touch_boost_add_policy(domain, policy);
			if (ret)
				break;
		}
	}
	mutex_unlock(&qos_lock);
	if (ret)
		pr_err("walleye_touch_boost: cannot add CPU %u QoS request: %d\n",
		       domain->cpu, ret);
	return NOTIFY_OK;
}

static struct notifier_block touch_policy_notifier = {
	.notifier_call = touch_boost_policy_notify,
};

static void touch_boost_unregister_policies(void)
{
	struct touch_policy *domain;

	/* Stop accepting policies before the core can remove them without our notifier. */
	mutex_lock(&qos_lock);
	policies_enabled = false;
	for (domain = touch_policies; domain < touch_policies + ARRAY_SIZE(touch_policies);
	     domain++)
		touch_boost_remove_policy(domain);
	mutex_unlock(&qos_lock);
	cpufreq_unregister_notifier(&touch_policy_notifier, CPUFREQ_POLICY_NOTIFIER);
}

static void touch_boost_work(struct work_struct *work);
static DECLARE_DELAYED_WORK(touch_work, touch_boost_work);

static void touch_boost_work(struct work_struct *work)
{
	unsigned long flags, now;
	bool active, changed;

	spin_lock_irqsave(&touch_lock, flags);
	now = jiffies;
	active = !suspended && time_before(now, touch_deadline);
	changed = active != boosted;
	boosted = active;
	if (active)
		mod_delayed_work(system_highpri_wq, &touch_work, touch_deadline - now);
	spin_unlock_irqrestore(&touch_lock, flags);

	if (changed) {
		touch_boost_set_qos(active);
		if (active)
			atomic_long_inc(&activations);
	}
}

static void touch_boost_quiet(void)
{
	unsigned long flags;

	cancel_delayed_work_sync(&touch_work);
	spin_lock_irqsave(&touch_lock, flags);
	boosted = false;
	touch_deadline = jiffies;
	spin_unlock_irqrestore(&touch_lock, flags);
	touch_boost_set_qos(false);
}

static int touch_boost_pm_notify(struct notifier_block *nb, unsigned long event, void *data)
{
	unsigned long flags;

	switch (event) {
	case PM_SUSPEND_PREPARE:
	case PM_HIBERNATION_PREPARE:
	case PM_RESTORE_PREPARE:
		spin_lock_irqsave(&touch_lock, flags);
		suspended = true;
		spin_unlock_irqrestore(&touch_lock, flags);
		touch_boost_quiet();
		break;
	case PM_POST_SUSPEND:
	case PM_POST_HIBERNATION:
	case PM_POST_RESTORE:
		spin_lock_irqsave(&touch_lock, flags);
		suspended = false;
		spin_unlock_irqrestore(&touch_lock, flags);
		break;
	}
	return NOTIFY_OK;
}

static struct notifier_block touch_pm_notifier = {
	.notifier_call = touch_boost_pm_notify,
};

static unsigned int touch_boost_events(struct input_handle *handle,
				      struct input_value *values, unsigned int count)
{
	unsigned int i;

	for (i = 0; i < count; i++) {
		if (values[i].type != EV_ABS)
			continue;

		switch (values[i].code) {
		case ABS_MT_TRACKING_ID:
		case ABS_MT_POSITION_X:
		case ABS_MT_POSITION_Y:
			/* The input core holds the device event lock with IRQs disabled. */
			spin_lock(&touch_lock);
			if (!suspended) {
				touch_deadline = jiffies + msecs_to_jiffies(boost_ms);
				if (!boosted)
					mod_delayed_work(system_highpri_wq, &touch_work, 0);
			}
			spin_unlock(&touch_lock);
			return count;
		}
	}
	return count;
}

static bool touch_boost_match(struct input_handler *handler, struct input_dev *input)
{
	struct device *parent;
	struct resource i2c_bus;
	u32 address;

	if (profile_virtual_touch)
		return input->id.bustype == BUS_VIRTUAL &&
		       input->id.vendor == PROFILER_VENDOR &&
		       input->id.product == PROFILER_PRODUCT &&
		       input->name && !strcmp(input->name, PROFILER_DEVICE);

	if (input->id.bustype != BUS_RMI)
		return false;

	for (parent = input->dev.parent; parent; parent = parent->parent) {
		struct device_node *node = parent->of_node;

		if (of_device_is_compatible(node, "syna,rmi4-i2c"))
			return !of_property_read_u32(node, "reg", &address) &&
			       address == WALLEYE_TOUCH_I2C_ADDR &&
			       !of_address_to_resource(node->parent, 0, &i2c_bus) &&
			       i2c_bus.start == WALLEYE_TOUCH_I2C_BASE;
	}
	return false;
}

static int touch_boost_connect(struct input_handler *handler, struct input_dev *input,
				const struct input_device_id *id)
{
	int ret;

	if (touch_handle.dev)
		return -EBUSY;

	touch_handle.dev = input;
	touch_handle.handler = handler;
	touch_handle.name = "walleye-touch-boost";
	ret = input_register_handle(&touch_handle);
	if (ret)
		goto clear_handle;

	ret = input_open_device(&touch_handle);
	if (ret)
		goto unregister_handle;

	dev_info(&input->dev, "walleye-touch-boost attached\n");
	return 0;

unregister_handle:
	input_unregister_handle(&touch_handle);
clear_handle:
	touch_handle.dev = NULL;
	return ret;
}

static void touch_boost_disconnect(struct input_handle *handle)
{
	input_close_device(handle);
	touch_boost_quiet();
	input_unregister_handle(handle);
	handle->dev = NULL;
}

static const struct input_device_id touch_ids[] = {
	{
		.flags = INPUT_DEVICE_ID_MATCH_PROPBIT |
			 INPUT_DEVICE_ID_MATCH_EVBIT | INPUT_DEVICE_ID_MATCH_ABSBIT,
		.propbit = { [BIT_WORD(INPUT_PROP_DIRECT)] = BIT_MASK(INPUT_PROP_DIRECT) },
		.evbit = { [BIT_WORD(EV_ABS)] = BIT_MASK(EV_ABS) },
		.absbit = { [BIT_WORD(ABS_MT_TRACKING_ID)] = BIT_MASK(ABS_MT_TRACKING_ID) },
	},
	{ }
};

static struct input_handler touch_handler = {
	.events = touch_boost_events,
	.match = touch_boost_match,
	.connect = touch_boost_connect,
	.disconnect = touch_boost_disconnect,
	.passive_observer = true,
	.name = "walleye-touch-boost",
	.id_table = touch_ids,
};

static int __init touch_boost_init(void)
{
	struct touch_policy *domain;
	struct cpufreq_policy *policy;
	int ret;

	if (!of_machine_is_compatible("google,walleye"))
		return -ENODEV;
	if (boost_ms != TOUCH_BOOST_MS && boost_ms != 50)
		return -EINVAL;

	ret = cpufreq_register_notifier(&touch_policy_notifier, CPUFREQ_POLICY_NOTIFIER);
	if (ret)
		return ret;

	/* Subscribe to policy changes before looking up the already online clusters. */
	mutex_lock(&qos_lock);
	for (domain = touch_policies; domain < touch_policies + ARRAY_SIZE(touch_policies);
	     domain++) {
		if (domain->policy)
			continue;
		policy = cpufreq_cpu_get(domain->cpu);
		if (!policy) {
			ret = -ENODEV;
			break;
		}
		ret = touch_boost_add_policy(domain, policy);
		cpufreq_cpu_put(policy);
		if (ret)
			break;
	}
	mutex_unlock(&qos_lock);
	if (ret) {
		pr_err("walleye_touch_boost: CPU %u policy unavailable: %d\n", domain->cpu, ret);
		goto unregister_policies;
	}

	cpu_latency_qos_add_request(&touch_latency_request, PM_QOS_DEFAULT_VALUE);

	ret = register_pm_notifier(&touch_pm_notifier);
	if (ret)
		goto remove_latency_request;
	ret = input_register_handler(&touch_handler);
	if (ret)
		goto unregister_pm;

	return 0;

unregister_pm:
	unregister_pm_notifier(&touch_pm_notifier);
remove_latency_request:
	cpu_latency_qos_remove_request(&touch_latency_request);
unregister_policies:
	touch_boost_unregister_policies();
	return ret;
}

static void __exit touch_boost_exit(void)
{
	input_unregister_handler(&touch_handler);
	unregister_pm_notifier(&touch_pm_notifier);
	cpu_latency_qos_remove_request(&touch_latency_request);
	touch_boost_unregister_policies();
}

module_init(touch_boost_init);
module_exit(touch_boost_exit);
MODULE_DESCRIPTION("Bounded Walleye touchscreen CPU frequency and idle latency requests");
MODULE_LICENSE("GPL");
