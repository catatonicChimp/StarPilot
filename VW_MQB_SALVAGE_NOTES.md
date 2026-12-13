# VW MQB Salvage — Coordination Notes

Branches re-based onto `testing` (`df0921ee`) in `catatonicChimp/StarPilot`, plus the
corresponding opendbc-fork mirror mapping. Car-code changes are **path-identical** between the
two repos (`opendbc_repo/opendbc/car/...` in StarPilot ↔ `opendbc/car/...` in `catatonicChimp/opendbc`),
so mirroring is mechanical.

## StarPilot branches (pushed to origin)

| StarPilot branch | Contents |
|---|---|
| `vw-gas-override-upstream` | Branch A — upstream #3165+#3135 (positive accel override) |
| `vw-gas-override` | Branch B — existing (zero-accel + panda safety) |
| `vw-fcw-cluster` | FCW #3128 → MQB/PQ cluster `ACC_Akustik_02`/`ACA_Akustik2` |
| `vw-stopping-rebase` | commit `5f1091255` ESP stop handover |
| `vw-main-switch-cancel-rebase` | O/I switch = cancel |
| `vw-set-speed-marker-rebase` | set-speed marker |
| `vw-camera-speed-limit-rebase` | camera speed-limit signs |
| `vw-hca-startstop-rebase` | ignore HCA fault during Start/Stop |
| `vw-kmatrix-rebase` | K-Matrix alignment |
| `vw-cluster-lane-display` | lane-line-dbc + cluster-lane-lines + hcca-lane-display |
| `vw-lead-icon-rebase` | lead icon + radar logging + slc target |

## opendbc-fork mirror mapping (`catatonicChimp/opendbc`)

Existing `vw-mqb-*` branches are **stale** (pre-refactor). Re-base onto commaai `master` (`3846073c`)
and apply the corresponding `opendbc/car/` change:

| opendbc branch | StarPilot source |
|---|---|
| `vw-mqb-gas-override` | `vw-gas-override-upstream` (gas override) |
| `vw-mqb-fcw-cluster` *(new)* | `vw-fcw-cluster` |
| `vw-mqb-stopping` | `vw-stopping-rebase` |
| `vw-mqb-main-switch-cancel` | `vw-main-switch-cancel-rebase` |
| `vw-mqb-set-speed-marker` | `vw-set-speed-marker-rebase` |
| `vw-mqb-camera-speed-limit` *(new)* | `vw-camera-speed-limit-rebase` |
| `vw-mqb-hca-startstop` | `vw-hca-startstop-rebase` |
| `vw-mqb-kmatrix` | `vw-kmatrix-rebase` |
| `vw-mqb-lane-line-dbc` + hcca + cluster-lane-lines | `vw-cluster-lane-display` |
| `vw-mqb-lead-icon-oplong` + radar-logging | `vw-lead-icon-rebase` |

Only the `opendbc_repo/opendbc/**` files mirror; the `openpilot/selfdrive/**`, `openpilot/starpilot/**`
and `panda/**` changes stay in StarPilot only.

## upstream-sync.json

`upstream-sync.json` pins `opendbc_repo` to commaai/opendbc `35f7e081`. **When re-vendoring**
(after the opendbc-fork branches are merged/PR'd upstream), bump that commit to the new commaai
opendbc head and re-sync `opendbc_repo` from it.

## Tier C safety finding (step 8)

MQB safety (`longitudinal_accel_checks`, identical in StarPilot and commaai master) only allows
`inactive_accel = 3.01 m/s²` during gas press. So:

- **Branch A (#3165+#3135) does NOT avoid the firmware rebuild** — it sends positive accel during
  override, which panda blocks on MQB. #3165 has no MQB safety change (PR deficiency).
- **Branch B (`vw-gas-override`)** carries a minimal safety exception (allow exactly zero) + rebuilt
  firmware. Keep it; to adopt Branch A's positive-accel behavior, extend the exception to zero-to-positive
  and rebuild firmware again.

## Open follow-ups (todo)

- Build a cluster-dashboard replay UI (HCCA, lane lines, lead icon, SLC target, speed icons, FCW) that
  replays a comma route and renders what the VW cluster would show.
- Compare non-opLong (factory ACC) vs opLong routes' stop profiles to judge `5f1091255` vs factory ACC.
