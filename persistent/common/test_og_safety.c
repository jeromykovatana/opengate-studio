/* Host unit tests for og_safety.c (Rules A-E + storm + broken-claim + self-removal).
 * Exercises every invariant in temporary host directories before building camera binaries.
 */
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "og_safety.h"

#define CHECK(cond) do { \
    if (!(cond)) { \
        fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
        abort(); \
    } \
} while (0)

static void touch_file(const char *path) {
    FILE *f = fopen(path, "w");
    CHECK(f != NULL);
    fclose(f);
}

static int file_exists(const char *path) {
    struct stat st;
    return stat(path, &st) == 0;
}

static void rm_rf_dir(const char *dir) {
    char cmd[512];
    snprintf(cmd, sizeof(cmd), "rm -rf '%s'", dir);
    int rc = system(cmd);
    (void)rc;
}

static void make_env(char *root, size_t root_cap, char *set_dir, char *ram_dir,
                     char *daemon_path, struct og_safety_cfg *cfg) {
    snprintf(root, root_cap, "/tmp/og_safety_test_XXXXXX");
    CHECK(mkdtemp(root) != NULL);
    snprintf(set_dir, 256, "%s/setting", root);
    snprintf(ram_dir, 256, "%s/ram", root);
    snprintf(daemon_path, 256, "%s/opengated", set_dir);
    CHECK(mkdir(set_dir, 0755) == 0);
    CHECK(mkdir(ram_dir, 0755) == 0);
    touch_file(daemon_path);
    cfg->setting_dir = set_dir;
    cfg->ram_dir = ram_dir;
    cfg->daemon_path = daemon_path;
}

static void test_rule_d_claim(void) {
    char root[128], set_dir[256], ram_dir[256], daemon_path[256];
    struct og_safety_cfg cfg;
    make_env(root, sizeof(root), set_dir, ram_dir, daemon_path, &cfg);

    /* First process claims the boot; second loses; storm of 8 callers still yields 1 winner. */
    CHECK(og_claim_boot(&cfg) == OG_CLAIM_WON);
    for (int i = 0; i < 8; i++) {
        CHECK(og_claim_boot(&cfg) == OG_CLAIM_LOST);
    }

    /* Missing/unwritable ram_dir fails toward removal (OG_CLAIM_WON) per Rule D. */
    struct og_safety_cfg bad = { set_dir, "/nonexistent_og_ram_dir_12345", daemon_path };
    CHECK(og_claim_boot(&bad) == OG_CLAIM_WON);

    rm_rf_dir(root);
    printf("PASS  test_rule_d_claim\n");
}

static void test_rule_a_nocard(void) {
    char root[128], set_dir[256], ram_dir[256], daemon_path[256];
    struct og_safety_cfg cfg;
    make_env(root, sizeof(root), set_dir, ram_dir, daemon_path, &cfg);

    /* 1st no-card boot -> RUN_STOCK, daemon stays installed, og_nocard.1 created. */
    CHECK(og_safety_gate(&cfg, 0) == OG_ACT_RUN_STOCK);
    CHECK(file_exists(daemon_path));
    char nc1[300];
    snprintf(nc1, sizeof(nc1), "%s/og_nocard.1", set_dir);
    CHECK(file_exists(nc1));

    /* Inserting a card clears the no-card streak and allows PROCEED. */
    CHECK(og_safety_gate(&cfg, 1) == OG_ACT_PROCEED);
    CHECK(!file_exists(nc1));

    /* Two consecutive no-card boots -> REMOVE and og_remove_self unlinks daemon + markers. */
    CHECK(og_safety_gate(&cfg, 0) == OG_ACT_RUN_STOCK);
    CHECK(og_safety_gate(&cfg, 0) == OG_ACT_REMOVE);
    CHECK(og_remove_self(&cfg) == 0);
    CHECK(!file_exists(daemon_path));
    CHECK(!file_exists(nc1));

    rm_rf_dir(root);
    printf("PASS  test_rule_a_nocard\n");
}

static void test_rule_b_crash_counter(void) {
    char root[128], set_dir[256], ram_dir[256], daemon_path[256];
    struct og_safety_cfg cfg;
    make_env(root, sizeof(root), set_dir, ram_dir, daemon_path, &cfg);

    /* Boot 1: proceed, note attempt, simulate healthy 60s survival -> clear. */
    CHECK(og_safety_gate(&cfg, 1) == OG_ACT_PROCEED);
    CHECK(og_note_attempt(&cfg) == 0);
    og_clear_attempts(&cfg);

    /* Boot 2: proceed, note attempt #1, crash before 60s (not cleared). */
    CHECK(og_safety_gate(&cfg, 1) == OG_ACT_PROCEED);
    CHECK(og_note_attempt(&cfg) == 0);

    /* Boot 3: still <=1 uncleared attempt -> proceed, note attempt #2, crash again. */
    CHECK(og_safety_gate(&cfg, 1) == OG_ACT_PROCEED);
    CHECK(og_note_attempt(&cfg) == 0);
    CHECK(og_note_attempt(&cfg) == -1); /* never notes a 3rd */

    /* Boot 4: 2 uncleared attempts -> REMOVE regardless of card presence. */
    CHECK(og_safety_gate(&cfg, 1) == OG_ACT_REMOVE);
    CHECK(og_remove_self(&cfg) == 0);
    CHECK(!file_exists(daemon_path));

    char a1[300], a2[300];
    snprintf(a1, sizeof(a1), "%s/og_attempt.1", set_dir);
    snprintf(a2, sizeof(a2), "%s/og_attempt.2", set_dir);
    CHECK(!file_exists(a1) && !file_exists(a2));

    rm_rf_dir(root);
    printf("PASS  test_rule_b_crash_counter\n");
}

static void test_rule_c_doubt_and_remove(void) {
    char root[128], set_dir[256], ram_dir[256], daemon_path[256];
    struct og_safety_cfg cfg;
    make_env(root, sizeof(root), set_dir, ram_dir, daemon_path, &cfg);

    /* Impossible state: og_attempt.3 present -> REMOVE. */
    char a3[300], nc2[300], dmode[300], dboot[300];
    snprintf(a3, sizeof(a3), "%s/og_attempt.3", set_dir);
    snprintf(nc2, sizeof(nc2), "%s/og_nocard.2", set_dir);
    snprintf(dmode, sizeof(dmode), "%s/open_gate.dat", set_dir);
    snprintf(dboot, sizeof(dboot), "%s/opengated_boot.txt", set_dir);
    touch_file(a3);
    CHECK(og_safety_gate(&cfg, 1) == OG_ACT_REMOVE);
    og_clear_attempts(&cfg);
    CHECK(!file_exists(a3));

    /* Impossible state: og_nocard.2 present when no card -> REMOVE. */
    touch_file(nc2);
    CHECK(og_safety_gate(&cfg, 0) == OG_ACT_REMOVE);

    /* Unreadable / corrupt setting_dir (file instead of dir -> ENOTDIR) -> doubt -> REMOVE. */
    char bad_set[300];
    snprintf(bad_set, sizeof(bad_set), "%s/not_a_dir", root);
    touch_file(bad_set);
    struct og_safety_cfg bad = { bad_set, ram_dir, daemon_path };
    CHECK(og_safety_gate(&bad, 1) == OG_ACT_REMOVE);

    /* og_remove_self cleans up daemon + all counters + state files, leaves setting_dir intact. */
    touch_file(dmode);
    touch_file(dboot);
    CHECK(og_remove_self(&cfg) == 0);
    CHECK(!file_exists(daemon_path));
    CHECK(!file_exists(nc2));
    CHECK(!file_exists(dmode));
    CHECK(!file_exists(dboot));
    CHECK(file_exists(set_dir));

    rm_rf_dir(root);
    printf("PASS  test_rule_c_doubt_and_remove\n");
}

int main(void) {
    test_rule_d_claim();
    test_rule_a_nocard();
    test_rule_b_crash_counter();
    test_rule_c_doubt_and_remove();
    printf("ALL og_safety host tests PASSED (4/4 suites)\n");
    return 0;
}
