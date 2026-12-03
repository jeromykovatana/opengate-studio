/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Coherent-state verdict for ILCE-6700 (A6700) 2.00 read-only check/dump (stock preflight vs open-gate applied). */
struct preflight_counts {
    unsigned int other;
    unsigned int cp_og_stock;
    unsigned int cp_og_target;
    unsigned int dmm_stock;
    unsigned int dmm_target;
    unsigned int dmm_runtime;
    unsigned int oz_stock;
    unsigned int oz_target;
    unsigned int oz_runtime;
    unsigned int ozg_stock;
    unsigned int ozg_runtime;
    unsigned int sc_stock;
    unsigned int sc_target;
    unsigned int mp_base_stock;
    unsigned int mp_base_target;
    unsigned int mp_hdr_stock;
    unsigned int mp_hdr_target;
};

static int sp_streq(const char *a, const char *b)
{
    while (*a && *a == *b) {
        a++;
        b++;
    }
    return *a == *b;
}

static int sp_starts_with(const char *s, const char *prefix)
{
    while (*prefix) {
        if (*s++ != *prefix++)
            return 0;
    }
    return 1;
}

static void observe_cp_site(struct preflight_counts *counts, const char *name,
                            int soft, int has_target, int st, int tg)
{
    if (sp_starts_with(name, "screen")) {
        if (st) counts->sc_stock++;
        else if (tg) counts->sc_target++;
        else counts->other++;
        return;
    }

    if (!soft) {
        if (st) counts->cp_og_stock++;
        else if (tg) counts->cp_og_target++;
        else counts->other++;
        return;
    }

    if (has_target && sp_starts_with(name, "dmm_site_")) {
        if (st) counts->dmm_stock++;
        else if (tg) counts->dmm_target++;
        else counts->dmm_runtime++;
    } else if (has_target && sp_streq(name, "outsize")) {
        if (st) counts->oz_stock++;
        else if (tg) counts->oz_target++;
        else counts->oz_runtime++;
    } else if (!has_target && (sp_streq(name, "outsize_guard0") || sp_streq(name, "outsize_guard1"))) {
        if (st) counts->ozg_stock++;
        else if (tg) counts->other++;
        else counts->ozg_runtime++;
    } else {
        counts->other++;
    }
}

static void observe_mp_site(struct preflight_counts *counts, int is_header, int st, int tg)
{
    if (is_header) {
        if (st) counts->mp_hdr_stock++;
        else if (tg) counts->mp_hdr_target++;
        else counts->other++;
    } else {
        if (st) counts->mp_base_stock++;
        else if (tg) counts->mp_base_target++;
        else counts->other++;
    }
}

static const char *preflight_verdict(const struct preflight_counts *c)
{
    if (c->other != 0)
        return "\nVERDICT NOT READY\n";
    if (c->cp_og_stock == 54 && c->cp_og_target == 0 &&
        c->dmm_target == 0 && (c->dmm_stock + c->dmm_runtime == 4) &&
        c->oz_target == 0 && (c->oz_stock + c->oz_runtime == 1) &&
        (c->ozg_stock + c->ozg_runtime == 2) &&
        c->sc_stock == 5 && c->sc_target == 0 &&
        c->mp_base_stock == 381 && c->mp_base_target == 0 &&
        c->mp_hdr_stock == 21 && c->mp_hdr_target == 0)
        return "\nVERDICT READY (stock preflight)\n";
    if (c->cp_og_target == 54 && c->cp_og_stock == 0 &&
        c->dmm_target == 4 &&
        c->oz_target == 1 &&
        (c->ozg_stock + c->ozg_runtime == 2) &&
        c->sc_target == 5 && c->sc_stock == 0 &&
        c->mp_base_target == 381 && c->mp_base_stock == 0 &&
        c->mp_hdr_target == 21 && c->mp_hdr_stock == 0)
        return "\nVERDICT READY (open-gate target active)\n";
    if (c->cp_og_stock + c->cp_og_target == 54 &&
        c->dmm_stock + c->dmm_target + c->dmm_runtime == 4 &&
        c->oz_stock + c->oz_target + c->oz_runtime == 1 &&
        (c->ozg_stock + c->ozg_runtime == 2) &&
        c->sc_stock + c->sc_target == 5 &&
        c->mp_base_stock + c->mp_base_target == 381 &&
        c->mp_hdr_stock + c->mp_hdr_target == 21)
        return "\nVERDICT MIXED (partial open-gate state)\n";
    return "\nVERDICT NOT READY\n";
}
