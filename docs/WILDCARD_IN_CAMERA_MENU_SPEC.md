# Wildcard In-Camera Menu & Zero-Flash RAM Architecture Spec (`zve1_202` / `fx3_702` / `a7s3_501`)

> [!IMPORTANT]
> **100% Volatile RAM Only (`persistent_writes: false`):** Every design, loader, and experimental binary in [src/wildcard_ram/](file:///Users/jeromykovatana/Camera%20Upgrades/sony-opengate-studio/src/wildcard_ram/) strictly forbids `nflasha*`, `boot0`/`boot1`, `BK4`/`BACKUP.BIN` writes, `WBI2`/`appFw.so` disk patching, and `pwrite64` syscalls. Power-cycling / pulling the battery restores stock camera state.

---

## 1. Proven Zero-Flash Architecture Synthesis

1. **Pilot Baseline vs. Native ZV-E1 Targets (`scripts/map_pilot_offsets.py`):**
   - Naive Pilot offset mapping resolved only 8 unique symbols out of 73 on ZV-E1 2.02 (`research/pilot_zve1_ap_offset_map.json`).
   - Legacy Pilot `ap_flash` / persistent write patterns are **rejected**. All ZV-E1 2.02, FX3 7.02, and a7S III 5.01 work uses strict volatile COW `mprotect` + GOT redirection.
2. **Dynamic Menu Slots (`a7iv-open-gate-test` / `dsqmenu_v6.json`):**
   - `dsqmenu_v6.json` (replacing upstream `dsqmenu_v5.json`) places a synthetic item inside `Setup -> Operation Customize`, chains `TextSprite::setString` via GOT hook, and gates scaler tweaks cleanly.
3. **Stage-1 -> Stage-2 `/tmp_wbshd/` Pinning & Safe Feature COW (`Mehanna98/sony-a6700-open-gate`):**
   - **`a6700_og_menu_ram.c` Stage-1/Stage-2 lifecycle:**
     - `libJiritsu.so` executes `/tmp/jiritsu/libJit.so` via `.plt dlopen(..., RTLD_LAZY)` and immediately calls `dlclose(h)` on return.
     - Stage-1 copies itself via `openat`/`read`/`write`/`close` (zero `pwrite64`) to volatile `/tmp_wbshd/libWcStage2.so`, calls `libJiritsu.so`'s `.plt dlopen(..., RTLD_NOW=2)`, immediately calls `unlinkat("/tmp_wbshd/libWcStage2.so", 0)`, and calls `.plt dlclose(h)` if Stage-2 aborted without publishing `GOT_MENU_TABLE`.
     - Stage-2 remains resident in unlinked volatile RAM, verifies Pass-0/1 preimages, clones `MENU_TABLE` into `.bss`, installs `TextSprite::setString` GOT hook, and publishes `GOT_MENU_TABLE` last.
   - **`a6700_features_ram.c` COW guard:**
     - Uses `mprotect(PROT_READ|PROT_WRITE)` on `.rodata`/`PT_LOAD[1]` PID/feature entries only after Pass-0/1 preimage match; never mutates unprobed `.bss` counters (`exclusion_manager`) without live verification.

---

## 2. Cross-Body Offset Mapping (`zve1_202`, `fx3_702`, `a7s3_501`, `a6700` ref)

### 2a. `libJiritsu.so` `.plt` Stubs & `appFw.so` Segment Layouts

All unpacked ELF targets share `PT_LOAD[1]` `vaddr - offset == 0x10000`.

| Target / Field | `a6700` (Reference) | `zve1_202` (`32000_08.2025101101`) | `fx3_702` (`39180_21.2025122503`) | `a7s3_501` (`39183_16.2026041504`) |
| --- | --- | --- | --- | --- |
| `libJiritsu.so` size (B) | `233416` | `237512` | `225200` | `229296` |
| `libJiritsu.so` SHA-256 | `f515adb3...0e` | `b260595f...f2` | `bdef58b2...d9` | `cfc13419...d0` |
| `libJiritsu.so` `.plt dlsym` | `0x60e0` (got `0x481c8`) | `0x60e0` (got `0x491c8`) | `0x5e00` (got `0x461c8`) | `0x5dc0` (got `0x471c8`) |
| `libJiritsu.so` `.plt dlopen` | `0x63f0` (got `0x48350`) | `0x63f0` (got `0x49350`) | `0x6120` (got `0x46358`) | `0x60e0` (got `0x47358`) |
| `libJiritsu.so` `.plt dlclose` | `0x64b0` (got `0x483b0`) | `0x64b0` (got `0x493b0`) | `0x61f0` (got `0x463c0`) | `0x61b0` (got `0x473c0`) |
| `appFw.so` size (B) | `89027992` | `99762272` | `79015712` | `97781960` |
| `appFw.so` SHA-256 | `e65fd595...f3` | `88146fa5...f8` | `545c5053...0f` | `eba89299...81` |
| `appFw.so` `PT_LOAD[0]` VA | `0x0..0x4488eed` | `0x0..0x4afa87d` | `0x0..0x3d0f79d` | `0x0..0x502835f` |
| `appFw.so` `PT_LOAD[1]` off / VA | `0x4489aa0` / `0x4499aa0` | `0x4afa8f8` / `0x4b0a8f8` | `0x3d10000` / `0x3d20000` | `0x5028800` / `0x5038800` |
| `appFw.so` `PT_LOAD[1]` filesz / memsz | `0x105d308` / `0x1044f120` | `0x1428f78` / `0x4b874c0` | `0xe4a730` / `0x60a5778` | `0xd178d8` / `0x3e94b20` |

### 2b. `appFw.so` GOT, `MENU_TABLE`, `PAGE_TABLE`, and Controller Hooks

Note an architectural split confirmed by ELF inspection: **`a6700` & `fx3_702`** use `0x58`-byte `PAGE_TABLE` entries and button-handler GOT setup blocks, whereas **`zve1_202` & `a7s3_501`** use **`0x60`-byte `PAGE_TABLE` entries**, `0xb8`-byte item/option descriptors (`VISIBILITY_OK` at `+0x70`), and `GOT_CTRL_293_VT` / `GOT_CTRL_2A7_VT` controller vtables with switch dispatchers.

| Symbol / Structure | `a6700` | `zve1_202` | `fx3_702` | `a7s3_501` | Verification Status |
| --- | --- | --- | --- | --- | --- |
| `GOT_MENU_TABLE` | `0x4ea8a68` | `0x5641048` | `0x4755ad0` | `0x59617b0` | Verified `.rela.dyn` |
| `MENU_TABLE_OFF` | `0x44b8ab0` | `0x4b30f18` | `0x3d24150` | `0x5062538` | Verified `PT_LOAD[1]` |
| `MENU_GROUP_STRIDE` / `SIZE` | `0x1f20` / `0xf908` | `0x2428` / `0x12148` | `0x1b30` / `0xd988` | `0x2e10` / `0x17088` | Verified |
| `CUSTOM_GROUP_OFF` (`Setup -> Op. Customize`) | `+0xde68` (`gid=0x31`, `rid=0x020061bb`, `cnt=12`) | `+0x10200` (`gid=0x32`, `rid=0x02006065`, `cnt=17`) | `+0xc248` (`gid=0x2f`, `rid=0x020061c4`, `cnt=12`) | `+0x14848` (`gid=0x34`, `rid=0x02006065`, `cnt=18`) | Verified (`0x18` item stride) |
| `CUSTOM_FREE_SLOT_OFF` (next slot) | `+0xdf98` (free) | `+0x103a8` (8 free slots to `+0x10468`) | `+0xc378` (free) | `+0x149f8` (`18*0x18` after `+0x14858`) | Verified (`zve1` zero bytes checked) |
| `GOT_PAGE_TABLE` | `0x4e48818` | `0x5610870` | `0x46f62e8` | `0x592c668` | Verified `.got` |
| `PAGE_TABLE_OFF` (`stride` / `cnt`) | `0x44ca518` (`0x58` / `0x319`) | `0x4b454c0` (`0x60` / `0x347`) | `0x3d33b18` (`0x58` / `0x2f5`) | `0x50846d8` (`0x60` / `0x36d`) | Verified |
| `PAGE[0x293]` (`vf` / `cf`) | `0x25cb2ec` / `0x252dd08` | `0x1e4c860` / `0x1deb4c4` | `0x2137da4` / `0x2017820` | `0x1e56f44` / `0x1d5f930` | Verified |
| `PAGE[0x2a7]` (`vf` / `cf`) | `0x25caaec` / `0x2539838` | `0x1ef5d00` / `0x1ded6dc` | `0x212d47c` / `0x2023890` | `0x1db6e44` / `0x1d61e1c` | Verified |
| `PAGE[0x260]` (`vf` / `cf`) | `0x260da88` / `0x250e390` | `0x1e7c058` / `0x1de5c24` | `0x213d04c` / `0x1ff7c6c` | `0x1dc3898` / `0x1d59b04` | Verified |
| `GOT_SET_STRING_CSTR` (`TextSprite::setString(const char*)`) | `0x4f1f010` | `0x567d010` | `0x47cc010` | `0x59a3010` | Verified `.rela.plt` |
| `GOT_SET_STRING_RID` (`TextSprite::setString(uint32_t)`) | `0x4f1fe98` | `0x567df48` | `0x47ccd40` | `0x59a40b0` | Verified `.rela.plt` |
| `ACCESSOR_VTABLE_OFF` / `GOT_ISNAV_TABLE` | `0x4b4dbd0` / `0x4e5b430` | `0x5453f90` / `0x5619d90` | `0x4316878` / `0x4708c70` | `0x5843a58` / `0x59369a8` | Verified |
| `VISIBILITY_OK_OFF` (`mov w0,#1; ret`) | `0x2351858` (`+0x20`) | `0x1d2dcf4` (`+0x70`) | `0x1e34b14` (`+0x50`) | `0x1c5dd98` (`+0x70`) | Verified |
| `GOT_NONSETTING_TREE` / `TREE_INSERT_OFF` | `0x4ea32e0` / `0x236c014` | `0x565c260` / `0x1d5ddf8` | `0x47abe48` / `0x1e4cb1c` | `0x597f078` / `0x1c90710` | Verified |
| `NONSETTING_TREE_OFF` (`.bss`) | `0x8394be0` | `0x75ca318` | `0x78ab070` | `0x75aafb8` | **Needs Live `Zprobe`** |
| `GOT_CTRL_293_VT` / `GOT_CTRL_2A7_VT` | `0x4ed84a0` (`BTN_CONFIRM`) | `0x562a910` (`0x55d7dc0`) / `0x5611b90` (`0x55db910`) | `0x47b4f50` (`LAYOUT_293=0x44fe880`) | `0x59791f0` (`0x58fd240`) / `0x5961038` (`0x58eb128`) | Verified (`Needs Live Probe` for `.bss` switch state) |

---

## 3. ZV-E1 2.02 Pro Feature Audit

### 3.1 Native FTP Transfer (`zve1-open-gate-test` #11)

- **UI & Daemon Readiness:** ZV-E1 2.02 ships `libInfraFtpClient.so`, `libcurl.so.4.8.0`, `libssh2.so.1.0.1`, `libssl.so.3.0`, plus full `appFw.so` controllers (`scr7160_0011_wi_fi_controller::open_screen_by_ftp_transfer_state()`, `scr7161_0002_controller`, `dlg_net001_controller`, `remote_presenter::set_auto_ftp_transfer_target_*`, `PRM_setting_ftp_function`, Network menu subgroup `0x2e` at `mt+0xf5e8` `rid=0x21c6b7a`).
- **Two Verified Static Preimage Gates (`Z19`):**
  1. **PID Support Table (`0x4ff4c00`, stride `0x18`, max PID `0x31d4`):** Checked by `0x28f9040` (`cmp x3, &0x28f8e50`) and `0x28f8fb0` (`blr x3`). All 11 FTP PIDs (`0x05a5..0x05ad`, `0x05af`, `0x086b`) have `q0 = appfw_base + 0x28f8e50` (`sentinel -> 0`), `q1 = 0`, `q2 = 0`. Replacing `q0` via volatile COW with `appfw_base + 0x28f8e48` (`mov w0, #1; ret`) unlocks both checks.
  2. **Model Feature Lookup Table (`.rodata` `0x35732a8`):** Checked by `0x1914a24` inside `set_remote_setting_support_info` (`0x2fdea38`). ZV-E1's model index `*(u32*)(appfw_base + 0x567f480) == 0x18`, where `0x35732a8[0x18] == 0` (triggering `"FTP Setting NG"` / `"FTP Activation NG"`). Flipping `0x35732a8[0x18]` to `1` via `.rodata` COW clears Gate 2.
- **Unprobed Runtime Gates (Fail-Closed -> Live `Zprobe` Required):**
  - FTP menu `0x5502f28` visibility predicate `0x1cb942c` reads `.bss` `0x7e45b80` (`0x28ac12c`, expects `== 2`), `0x33d7cac`/`0x33d7ff0` issues IPC `0x10006`/`0x10007` (`0x8f017a8`), and `0x7e2a260` runtime PID/exclusion maps live in `.bss`. `libJit_zv_Z19.so` strictly touches **only** the verified static `PT_LOAD[1]` + `.rodata` gates and never guesses `.bss` offsets.

### 3.2 Power-Off Shutter Curtain — **FAIL CLOSED (Grade D / Hardware-Stripped)**

- ZV-E1 has no mechanical shutter (`PRM_FEATURE_MANAGER_mecha_shutter` -> `MECHA_SHUTTER_NOT_AVAILABLE`).
- `SHUTTER_WHEN_POWER_OFF` has `0` string hits in `zve1/appFw.so`, and PID `0x06b2` (`0x4ffecb0`) points to `0x28f8e50`. Permanently excluded; zero RAM patches emitted.

### 3.3 De-Squeeze Display (`1.33x-1.7x` & `1.33V-1.7V`) — **FAIL CLOSED FOR SCALER IPC (Probe/Stage-2 Menu Ready)**

- Retail ZV-E1 2.02 has `zv_desq` (`0x54e2ea8`, `page_id=0x2cf`) and 3 stock `zv_desq_opt` entries (`0x54818c0`, stride `0xb8`, `0xc17..0xc19`: Off / `1.3x` / `2.0x`, `VISIBILITY_OK = 0x1d2dcf4`).
- `1.5x`, `1.7`, and `MARKER_ASPECT` have `0` string hits in `zve1/appFw.so`, and `cpapp-b.bin` has `0` hits for `ANAMO`/`DESQUEEZE`. Scaling ratios are dispatched via imaging IPC `PID_SET_ANAMO_DESQUEEZE_SCALE` (`0x4164`, `0x1886ce8 -> 0x33eca50`).
- Therefore custom `1.33V-1.7V` ratio injection fails closed until `0x4164` IPC payload probing is performed; Stage-2 `GOT_SET_STRING_CSTR` (`0x567d010`) + `MENU_TABLE` cloning (`Z20`) provides the verified label/menu-slot foundation without flashing.

---

## 4. Built Helpers, Relocation Checker & Read-Only Probe Protocol

Built with `ziglang 0.13.0` (`clang version 18.1.6`) via [build_wildcard_ram.py](file:///Users/jeromykovatana/Camera%20Upgrades/sony-opengate-studio/src/wildcard_ram/build_wildcard_ram.py) and gated by [wildcard_reloc_check.py](file:///Users/jeromykovatana/Camera%20Upgrades/sony-opengate-studio/src/wildcard_ram/wildcard_reloc_check.py) + [reloc_guard.py](file:///Users/jeromykovatana/Camera%20Upgrades/sony-opengate-studio/src/common/reloc_guard.py):

| Artifact | Role | Size (`< 65,520`) | Pre-Link / Post-Link `ABS`/`MOVW` Relocs | `pwrite64` | Persistent Writes |
| --- | --- | --- | --- | --- | --- |
| [libJit_zv_Zprobe.so](file:///Users/jeromykovatana/Camera%20Upgrades/sony-opengate-studio/src/wildcard_ram/libJit_zv_Zprobe.so) | Read-only live probe (`zv_wc_probe.txt`) | `12624` B | `0` / `0` | `0` | `false` |
| [libJit_zv_Z19.so](file:///Users/jeromykovatana/Camera%20Upgrades/sony-opengate-studio/src/wildcard_ram/libJit_zv_Z19.so) | ZV-E1 static FTP PID + `.rodata` COW enabler | `5176` B | `0` / `0` | `0` | `false` |
| [libJit_zv_Z20.so](file:///Users/jeromykovatana/Camera%20Upgrades/sony-opengate-studio/src/wildcard_ram/libJit_zv_Z20.so) | ZV-E1 Stage-1 -> Stage-2 `/tmp_wbshd/` + GOT hook | `7568` B | `0` / `0` | `0` | `false` |

### Live Read-Only Probe Protocol (`Zprobe` First)

Before testing any `.bss`-dependent exclusion or custom-key mutation on hardware:
1. Verify `Zprobe` Pass-0/1/2/3 in Unicorn (`tests/test_wildcard_ram.py`).
2. Only with explicit user approval for live USB testing, run `libJit_zv_Zprobe.so` first to inspect `/tmp/jiritsu/zv_wc_probe.txt` (`MODEL_IDX`, `FTP_SENTINELS`, `FTP_BSS_STATE`, `RT_PID_HDR`, `CUSTOM_CNT`, `SLOT17_FREE`, and live GOT pointers) without modifying any byte of camera RAM or flash.
3. For `Z19` / `Z20`, any preimage mismatch in Pass-0 or Pass-1 aborts cleanly (`RESULT=ABORT_*`) with zero writes, and Stage-1 invokes `.plt dlclose` if Stage-2 fails to publish `GOT_MENU_TABLE`.
