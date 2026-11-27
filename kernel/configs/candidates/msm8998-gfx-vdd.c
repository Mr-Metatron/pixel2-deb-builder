// SPDX-License-Identifier: GPL-2.0-only
/* MSM8998 first three GPU OPPs; stock GFX memory-ACC bit sequencing. */
#include <linux/bitops.h>
#include <linux/mfd/syscon.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/regmap.h>
#include <linux/regulator/consumer.h>
#include <linux/regulator/driver.h>
#include <linux/regulator/of_regulator.h>

#define GFX_ACC_SELECT 0xf004
#define GFX_ACC_LOW BIT(0)

static const unsigned int gfx_voltages[] = { 672000, 688000, 744000 };

struct gfx_vdd {
	struct regulator *supply;
	struct regmap *tcsr;
	unsigned int selector;
	bool enabled;
};

static int gfx_acc_set(struct gfx_vdd *gfx, unsigned int value)
{
	unsigned int actual;
	int ret;

	ret = regmap_update_bits(gfx->tcsr, GFX_ACC_SELECT, GFX_ACC_LOW, value);
	if (ret)
		return ret;
	/* Complete the MMIO write before a subsequent PMIC voltage decrease. */
	ret = regmap_read(gfx->tcsr, GFX_ACC_SELECT, &actual);
	if (ret)
		return ret;
	return (actual & GFX_ACC_LOW) == value ? 0 : -EIO;
}

static int gfx_apply_voltage(struct gfx_vdd *gfx, unsigned int sel)
{
	unsigned int value, target;
	int previous, ret;

	target = gfx_voltages[sel];
	value = sel == 2 ? 0 : GFX_ACC_LOW;
	previous = regulator_get_voltage(gfx->supply);
	if (previous <= 0)
		return previous ?: -ERANGE;

	/* Downstream CPR: lower ACC before lowering VDD; raise ACC after VDD.
	 * Do not undo the low ACC selection if a voltage decrease fails:
	 * it remains valid at the old, higher voltage, while the clock is low.
	 */
	if (target < previous) {
		ret = gfx_acc_set(gfx, value);
		if (ret)
			return ret;
	}
	ret = regulator_set_voltage(gfx->supply, target, target);
	if (ret)
		return ret;
	ret = regulator_get_voltage(gfx->supply);
	if (ret < 0)
		return ret;
	if (ret != target)
		return -ERANGE;
	if (target >= previous)
		return gfx_acc_set(gfx, value);
	return 0;
}

static int gfx_set_voltage_sel(struct regulator_dev *rdev, unsigned int sel)
{
	struct gfx_vdd *gfx = rdev_get_drvdata(rdev);
	int ret;

	if (sel >= ARRAY_SIZE(gfx_voltages))
		return -EINVAL;
	if (gfx->enabled) {
		ret = gfx_apply_voltage(gfx, sel);
		if (ret)
			return ret;
	}
	gfx->selector = sel;
	return 0;
}

static int gfx_get_voltage(struct regulator_dev *rdev)
{
	struct gfx_vdd *gfx = rdev_get_drvdata(rdev);

	/* A disabled virtual regulator has a queued selector; S1 reports
	 * the PMIC selector separately. First enable measures and applies it.
	 */
	if (!gfx->enabled)
		return gfx_voltages[gfx->selector];
	return regulator_get_voltage(gfx->supply);
}

static int gfx_enable(struct regulator_dev *rdev)
{
	struct gfx_vdd *gfx = rdev_get_drvdata(rdev);
	int ret;

	ret = regulator_enable(gfx->supply);
	if (ret)
		return ret;
	/* The bootloader can leave S1 at 752 mV with ACC bit 0 clear. */
	ret = gfx_apply_voltage(gfx, gfx->selector);
	if (ret) {
		regulator_disable(gfx->supply);
		return ret;
	}
	gfx->enabled = true;
	return 0;
}

static int gfx_disable(struct regulator_dev *rdev)
{
	struct gfx_vdd *gfx = rdev_get_drvdata(rdev);
	int ret;

	/* Both GPU and GX/SMMU have released this supply. Park at ACC1. */
	ret = gfx_apply_voltage(gfx, 0);
	if (ret)
		return ret;
	ret = regulator_disable(gfx->supply);
	if (!ret)
		gfx->enabled = false;
	return ret;
}

static int gfx_is_enabled(struct regulator_dev *rdev)
{
	struct gfx_vdd *gfx = rdev_get_drvdata(rdev);

	return gfx->enabled;
}

static const struct regulator_ops gfx_ops = {
	.list_voltage = regulator_list_voltage_table,
	.map_voltage = regulator_map_voltage_iterate,
	.get_voltage = gfx_get_voltage,
	.set_voltage_sel = gfx_set_voltage_sel,
	.enable = gfx_enable,
	.disable = gfx_disable,
	.is_enabled = gfx_is_enabled,
};

static const struct regulator_desc gfx_desc = {
	.name = "msm8998-gfx-vdd",
	.type = REGULATOR_VOLTAGE,
	.owner = THIS_MODULE,
	.ops = &gfx_ops,
	.n_voltages = ARRAY_SIZE(gfx_voltages),
	.volt_table = gfx_voltages,
	.enable_time = 500,
	/* Parent voting is owned by this driver. Do not set supply_name:
	 * the voltage callback calls the public parent regulator API, which
	 * must not run with a parent lock already held by the core.
	 */
};

static int gfx_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct regulator_config config = {};
	struct regulator_dev *rdev;
	struct gfx_vdd *gfx;
	int i, ret;

	gfx = devm_kzalloc(dev, sizeof(*gfx), GFP_KERNEL);
	if (!gfx)
		return -ENOMEM;
	gfx->tcsr = syscon_regmap_lookup_by_phandle(dev->of_node, "qcom,tcsr");
	if (IS_ERR(gfx->tcsr))
		return dev_err_probe(dev, PTR_ERR(gfx->tcsr), "TCSR unavailable\n");
	gfx->supply = devm_regulator_get(dev, "vdd");
	if (IS_ERR(gfx->supply))
		return dev_err_probe(dev, PTR_ERR(gfx->supply), "VDD unavailable\n");
	for (i = 0; i < ARRAY_SIZE(gfx_voltages); i++) {
		ret = regulator_is_supported_voltage(gfx->supply, gfx_voltages[i], gfx_voltages[i]);
		if (ret <= 0)
			return dev_err_probe(dev, ret < 0 ? ret : -EINVAL, "Unsupported VDD step\n");
	}
	config.dev = dev;
	config.of_node = dev->of_node;
	config.init_data = of_get_regulator_init_data(dev, dev->of_node, &gfx_desc);
	if (!config.init_data)
		return -EINVAL;
	config.driver_data = gfx;
	rdev = devm_regulator_register(dev, &gfx_desc, &config);
	return PTR_ERR_OR_ZERO(rdev);
}

static const struct of_device_id gfx_match[] = {
	{ .compatible = "qcom,msm8998-gfx-vdd" },
	{}
};
MODULE_DEVICE_TABLE(of, gfx_match);

static struct platform_driver gfx_driver = {
	.probe = gfx_probe,
	.driver = { .name = "msm8998-gfx-vdd", .of_match_table = gfx_match },
};
module_platform_driver(gfx_driver);
MODULE_DESCRIPTION("MSM8998 GPU voltage and memory-ACC sequencing candidate");
MODULE_LICENSE("GPL");
