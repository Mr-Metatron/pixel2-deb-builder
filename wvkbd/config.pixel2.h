// SPDX-License-Identifier: GPL-3.0-only
// Based on config.mobintl.h from wvkbd 0.21 by John Sullivan and contributors.

#define DEFAULT_FONT "Sans 12"
#define DEFAULT_ROUNDING 5

static const int transparency = 255;

struct clr_scheme schemes[] = {
    {
        .bg = {.bgra = {15, 15, 15, transparency}},
        .fg = {.bgra = {45, 45, 45, transparency}},
        .high = {.bgra = {100, 100, 100, transparency}},
        .swipe = {.bgra = {100, 255, 100, 64}},
        .text = {.color = UINT32_MAX},
        .text_press = {.color = UINT32_MAX},
        .text_swipe = {.color = UINT32_MAX},
        .font = DEFAULT_FONT,
        .rounding = DEFAULT_ROUNDING,
    },
    {
        .bg = {.bgra = {15, 15, 15, transparency}},
        .fg = {.bgra = {32, 32, 32, transparency}},
        .high = {.bgra = {100, 100, 100, transparency}},
        .swipe = {.bgra = {100, 255, 100, 64}},
        .text = {.color = UINT32_MAX},
        .text_press = {.color = UINT32_MAX},
        .text_swipe = {.color = UINT32_MAX},
        .font = DEFAULT_FONT,
        .rounding = DEFAULT_ROUNDING,
    },
};

static enum layout_id layers[] = {Full, Special, NumLayouts};
static enum layout_id landscape_layers[] = {Full, Special, NumLayouts};
