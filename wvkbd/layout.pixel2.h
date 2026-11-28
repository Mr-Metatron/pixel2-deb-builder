// SPDX-License-Identifier: GPL-3.0-only
// Based on layout.mobintl.h from wvkbd 0.21 by John Sullivan and contributors.

#define KBD_PIXEL_HEIGHT 250
#define KBD_PIXEL_LANDSCAPE_HEIGHT 150
#define KBD_KEY_BORDER 2

enum layout_id {
    Full,
    Special,
    Login,
    LoginSpecial,
    Index, // wvkbd reserves the final slot for its internal Compose index.
    NumLayouts,
};

#define COMMAND_ROW \
    {"ESC", "ESC", 1.1, Code, KEY_ESC, .scheme = 1}, \
    {"TAB", "TAB", 1.1, Code, KEY_TAB, .scheme = 1}, \
    {"CTRL", "CTRL", 1.35, Mod, Ctrl, .scheme = 1}, \
    {"ALT", "ALT", 1.1, Mod, Alt, .scheme = 1}, \
    {"|", "|", 1.0, Code, KEY_102ND}, \
    {"/", "?", 1.0, Code, KEY_SLASH}, \
    {"-", "_", 1.0, Code, KEY_MINUS}, \
    {"←", "←", 1.0, Code, KEY_LEFT, .scheme = 1}, \
    {"↓", "↓", 1.0, Code, KEY_DOWN, .scheme = 1}, \
    {"↑", "↑", 1.0, Code, KEY_UP, .scheme = 1}, \
    {"→", "→", 1.0, Code, KEY_RIGHT, .scheme = 1}, \
    {.type = EndRow}

#define NUMBER_ROW \
    {"1", "!", 1.0, Code, KEY_1}, \
    {"2", "@", 1.0, Code, KEY_2}, \
    {"3", "#", 1.0, Code, KEY_3}, \
    {"4", "$", 1.0, Code, KEY_4}, \
    {"5", "%", 1.0, Code, KEY_5}, \
    {"6", "^", 1.0, Code, KEY_6}, \
    {"7", "&", 1.0, Code, KEY_7}, \
    {"8", "*", 1.0, Code, KEY_8}, \
    {"9", "(", 1.0, Code, KEY_9}, \
    {"0", ")", 1.0, Code, KEY_0}, \
    {.type = EndRow}

static struct key keys_full[] = {
    COMMAND_ROW,
    NUMBER_ROW,

    {"q", "Q", 1.0, Code, KEY_Q},
    {"w", "W", 1.0, Code, KEY_W},
    {"e", "E", 1.0, Code, KEY_E},
    {"r", "R", 1.0, Code, KEY_R},
    {"t", "T", 1.0, Code, KEY_T},
    {"y", "Y", 1.0, Code, KEY_Y},
    {"u", "U", 1.0, Code, KEY_U},
    {"i", "I", 1.0, Code, KEY_I},
    {"o", "O", 1.0, Code, KEY_O},
    {"p", "P", 1.0, Code, KEY_P},
    {.type = EndRow},

    {.width = 0.5, .type = Pad},
    {"a", "A", 1.0, Code, KEY_A},
    {"s", "S", 1.0, Code, KEY_S},
    {"d", "D", 1.0, Code, KEY_D},
    {"f", "F", 1.0, Code, KEY_F},
    {"g", "G", 1.0, Code, KEY_G},
    {"h", "H", 1.0, Code, KEY_H},
    {"j", "J", 1.0, Code, KEY_J},
    {"k", "K", 1.0, Code, KEY_K},
    {"l", "L", 1.0, Code, KEY_L},
    {.width = 0.5, .type = Pad},
    {.type = EndRow},

    {"⇧", "⇧", 1.5, Mod, Shift, .scheme = 1},
    {"z", "Z", 1.0, Code, KEY_Z},
    {"x", "X", 1.0, Code, KEY_X},
    {"c", "C", 1.0, Code, KEY_C},
    {"v", "V", 1.0, Code, KEY_V},
    {"b", "B", 1.0, Code, KEY_B},
    {"n", "N", 1.0, Code, KEY_N},
    {"m", "M", 1.0, Code, KEY_M},
    {"⌫", "⌫", 1.5, Code, KEY_BACKSPACE, .scheme = 1},
    {.type = EndRow},

    {"#+=", "#+=", 1.5, NextLayer, .scheme = 1},
    {",", "<", 1.0, Code, KEY_COMMA},
    {"Space", "Space", 5.0, Code, KEY_SPACE},
    {".", ">", 1.0, Code, KEY_DOT},
    {"Enter", "Enter", 1.5, Code, KEY_ENTER, .scheme = 1},
    {.type = Last},
};

static struct key keys_special[] = {
    COMMAND_ROW,
    NUMBER_ROW,

    {"`", "~", 1.0, Code, KEY_GRAVE},
    {"=", "+", 1.0, Code, KEY_EQUAL},
    {"[", "{", 1.0, Code, KEY_LEFTBRACE},
    {"]", "}", 1.0, Code, KEY_RIGHTBRACE},
    {"\\", "|", 1.0, Code, KEY_BACKSLASH},
    {";", ":", 1.0, Code, KEY_SEMICOLON},
    {"'", "\"", 1.0, Code, KEY_APOSTROPHE},
    {",", "<", 1.0, Code, KEY_COMMA},
    {".", ">", 1.0, Code, KEY_DOT},
    {"⌫", "⌫", 1.0, Code, KEY_BACKSPACE, .scheme = 1},
    {.type = EndRow},

    {"⇧", "⇧", 2.0, Mod, Shift, .scheme = 1},
    {"Home", "Home", 1.6, Code, KEY_HOME, .scheme = 1},
    {"PgUp", "PgUp", 1.6, Code, KEY_PAGEUP, .scheme = 1},
    {"PgDn", "PgDn", 1.6, Code, KEY_PAGEDOWN, .scheme = 1},
    {"End", "End", 1.6, Code, KEY_END, .scheme = 1},
    {"Del", "Del", 1.6, Code, KEY_DELETE, .scheme = 1},
    {.type = EndRow},

    {"ABC", "ABC", 2.0, NextLayer, .scheme = 1},
    {"Space", "Space", 6.0, Code, KEY_SPACE},
    {"Enter", "Enter", 2.0, Code, KEY_ENTER, .scheme = 1},
    {.type = Last},
};

#include "login-keys.h"

static struct key no_compose_index[] = {{.type = Last}};

static struct layout layouts[NumLayouts] = {
    [Full] = {keys_full, "latin", "full", true},
    [Special] = {keys_special, "latin", "special", false},
    [Login] = {keys_login, "latin", "login", true},
    [LoginSpecial] = {keys_login_special, "latin", "login_special", false},
    [Index] = {no_compose_index, "latin", NULL, false},
};

#undef COMMAND_ROW
#undef NUMBER_ROW
