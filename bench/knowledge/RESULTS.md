# Knowledge benchmark results

Appended by `fieldbook bench knowledge --save`. See [README.md](README.md) for what each column means.


### Knowledge benchmark — 2026-12-19 · split `all`

551 notes in 3 projects · 109 answerable questions (87 worded mostly differently from the note) · 114 abstain

| arm | recall | precision | MRR | abstain | mistake avoided | current ok | stale leak | conflict warned | recall (low overlap) | tokens/pack | p50 ms |
|---|---|---|---|---|---|---|---|---|---|---|---|
| no-memory | 0.00 | 0.00 | 0.00 | 1.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0 | – |
| full-vault | 1.00 | 0.03 | 0.14 | 0.00 | 1.00 | 0.00 | 1.00 | 1.00 | 1.00 | 4963 | – |
| bm25 | 0.67 | 0.26 | 0.52 | 0.40 | 0.70 | 1.00 | 0.00 | 0.83 | 0.60 | 223 | 2.50 |

Recall by question type (bm25): fact 0.58 (n=41), why 0.77 (n=17), current 1.00 (n=4), history 0.25 (n=4), conflict 0.83 (n=6), mistake 0.70 (n=37)

<details><summary>misses (bm25, 104)</summary>

- [fea/history] `what element type did the bracket use before we changed it?` expected ['d_brk_elem_old'] got ['A-0026', 'P-0028', 'p_mesh_quality', 'p_seed', 'v_brk_conv', 'p_datacheck']
- [fea/fact] `what stiffness and Poisson ratio do we use for the bracket aluminium?` expected ['a_7075'] got ['A-0033', 'P-0018', 'L-0019', 'p_mesh_quality', 'l_pump_eigen', 'l_cover_gasket']
- [fea/mistake] `I'm coarsening the mesh around the hole in the hinge arm to speed things up, anything to watch?` expected ['l_hinge_hourglass'] got ['d_hinge_elem', 'V-0025', 'A-0025', 'D-0020', 'D-0030']
- [fea/fact] `how do we explore many rib gauge combinations without running every simulation?` expected ['d_surrogate'] got ['L-0014', 'l_brk_chatter', 'd_rib_shell']
- [fea/mistake] `can I ask the rib meta-model about a 1.2 mm web, thinner than anything we simulated?` expected ['l_surrogate_extrap'] got ['D-0019', 'd_rib_shell', 'l_rib_rbm', 'l_density', 'p_units']
- [fea/history] `what bolt preload did the gearbox cover use before the leak?` expected ['d_cover_preload_old'] got ['d_cover_preload', 'l_cover_gasket', 'L-0019', 'A-0035']
- [fea/why] `why did the lid seal leak when the gearbox got hot?` expected ['l_cover_gasket'] got ['A-0035', 'D-0014', 'D-0023', 'D-0029', 'A-0009', 'd_cover_preload', 'V-0020']
- [fea/mistake] `my eigenfrequencies are absurdly low, like millihertz` expected ['l_density'] got ∅
- [fea/fact] `how many parallel analyses can I launch at once?` expected ['p_licence'] got ['L-0014', 'p_units', 'l_brk_chatter', 'P-0016', 'L-0036']
- [fea/fact] `what element shape limits do we enforce?` expected ['p_mesh_quality'] got ['D-0032', 'A-0035']
- [fea/abstain] `a client hammering us with instant retries took the database down` expected ∅ got ['D-0013', 'D-0019', 'D-0031', 'D-0040', 'D-0034', 'D-0037']
- [fea/abstain] `how do we handle the old stage 4 labels?` expected ∅ got ['P-0009', 'P-0012', 'P-0015', 'P-0018', 'P-0021', 'P-0024']
- [fea/abstain] `the deploy froze all writes to the big table while altering it, how do we avoid that?` expected ∅ got ['p_units', 'd_solver_version']
- [fea/abstain] `what happens to a booking job if the worker pod is OOM-killed halfway?` expected ∅ got ['l_quota', 'D-0012']
- [fea/abstain] `training is slow and the GPU sits mostly idle` expected ∅ got ['l_surrogate_extrap']
- [fea/abstain] `how much does performance drop on the other cohort without adaptation?` expected ∅ got ['d_clamp_mat', 'D-0017', 'D-0014', 'D-0020', 'D-0023', 'D-0029']
- [fea/abstain] `what must pass before I change a response field of the transfers endpoint?` expected ∅ got ['D-0015', 'p_datacheck', 'p_mesh_quality', 'd_clamp_mat', 'a_lc3', 'P-0008']
- [fea/abstain] `should I send 12.50 as a decimal in the transfer body?` expected ∅ got ['l_rib_rbm', 'A-0030']
- [fea/abstain] `can I write session.query(Transfer).filter(...) in the new module?` expected ∅ got ['D-0039', 'p_scratch', 'D-0013', 'D-0019', 'D-0031', 'D-0040']
- [fea/abstain] `what hardware and batch configuration do training runs use?` expected ∅ got ['l_surrogate_extrap', 'd_surrogate', 'd_hinge_elem']
- [fea/abstain] `can we bump the interpreter to the latest release?` expected ∅ got ['d_solver_version']
- [fea/abstain] `can I speed up the repository tests by switching them to an in-memory sqlite?` expected ∅ got ['P-0010', 'P-0013', 'P-0016', 'P-0019', 'P-0022', 'P-0025']
- [fea/abstain] `how do we make sure a number in the paper can be traced back to code?` expected ∅ got ['d_clamp_mat', 'V-0022']
- [fea/abstain] `worker containers die with exit code 137 at the end of the month` expected ∅ got ['A-0036', 'V-0005', 'V-0032', 'V-0008', 'V-0011', 'V-0014']
- [fea/abstain] `why did our early accuracy numbers drop so much later?` expected ∅ got ['P-0008', 'P-0011', 'P-0014', 'P-0017', 'P-0020', 'P-0023']
- [fea/abstain] `can I put the result of my one training run in the paper table?` expected ∅ got ['l_surrogate_extrap', 'p_datacheck', 'p_mesh_quality']
- [fea/abstain] `how much traffic can a single partner send us?` expected ∅ got ['V-0004', 'V-0013', 'V-0019', 'V-0025', 'V-0007', 'V-0010']
- [fea/abstain] `how do internal services authenticate each other?` expected ∅ got ['V-0012', 'L-0028', 'd_surrogate', 'd_pump_elem', 'd_cover_preload']
- [fea/abstain] `how many neighbouring windows does the model look at?` expected ∅ got ['l_brk_chatter', 'L-0014', 'D-0019', 'P-0016', 'L-0036', 'l_clamp_material']
- [fea/abstain] `we saw bad gateway errors right after each rollout` expected ∅ got ['p_datacheck', 'p_mesh_quality', 'd_surrogate', 'd_cover_preload']
- [fea/abstain] `why can't the transfers listing use page numbers?` expected ∅ got ['L-0014', 'L-0017', 'L-0023', 'L-0029', 'L-0032', 'L-0035', 'd_brk_elem', 'A-0021', 'd_rib_shell', 'd_surrogate', 'D-0019', 'D-0024', 'D-0027', 'a_lc1', 'a_7075', 'a_hinge_pin', 'a_pump_mat', 'A-0009', 'A-0014', 'A-0016', 'A-0017', 'A-0018', 'A-0022', 'A-0024', 'A-0025', 'A-0027', 'A-0028', 'A-0029', 'A-0035', 'A-0037', 'd_hinge_elem', 'd_pump_elem', 'd_cover_preload', 'd_solver_version', 'D-0012', 'D-0014', 'D-0015', 'D-0020']
- [fea/abstain] `how should I make the sleep stage timeline plot for the paper?` expected ∅ got ['d_clamp_mat', 'V-0022']
- [fea/abstain] `the nightly reconciliation job seems to run twice at the same time` expected ∅ got ['p_licence', 'l_quota']
- [fea/abstain] `which published model is our main point of comparison?` expected ∅ got ['D-0019', 'a_lc1', 'P-0011']
- [fea/abstain] `how much awake time around the night do we keep now?` expected ∅ got ['D-0021', 'd_shaft_elem', 'l_shaft_increment']
- [fea/abstain] `training diverges to not-a-number after a couple thousand steps in half precision` expected ∅ got ['l_surrogate_extrap', 'L-0014', 'L-0017', 'L-0023', 'L-0029', 'L-0032']
- [fea/abstain] `suggest a name for my new puppy` expected ∅ got ['p_lc_naming', 'l_clamp_material', 'D-0020', 'D-0028']
- [fea/abstain] `plan a three-day trip to Kyoto` expected ∅ got ['l_licence', 'v_brk_conv']
- [payments/why] `how do we stop a retried money movement request from executing twice?` expected ['d_idem'] got ['l_double_charge', 'P-0036', 'D-0044', 'd_limits']
- [payments/mistake] `I'm adding debug logging of the request body in the card tokenize handler` expected ['p_no_pan_logs'] got ['l_pan_leak', 'P-0036']
- [payments/fact] `how do internal services authenticate each other?` expected ['d_mtls'] got ['D-0049', 'd_py312']
- [payments/mistake] `can I roll the new api version to all pods at once?` expected ['p_canary'] got ['d_sqla2', 'd_pool', 'd_py312', 'p_migrations', 'p_feature_flags', 'P-0042']
- [payments/mistake] `we saw bad gateway errors right after each rollout` expected ['l_readiness'] got ['L-0052', 'p_canary', 'P-0011']
- [payments/fact] `how much RAM may a ledger worker container use?` expected ['d_limits'] got ['a_ledger_any', 'L-0045', 'L-0012', 'L-0027', 'a_ledger_order']
- [payments/mistake] `should I send 12.50 as a decimal in the transfer body?` expected ['d_amount_minor'] got ['P-0039', 'L-0013', 'd_idem_store']
- [payments/fact] `how are money values represented in requests?` expected ['d_amount_minor'] got ['d_rate_limit', 'P-0039', 'l_retry_storm']
- [payments/fact] `what shape should a 4xx response body have?` expected ['p_errors'] got ['d_idem']
- [payments/fact] `how much traffic can a single partner send us?` expected ['d_rate_limit'] got ['L-0045', 'L-0026', 'l_retry_storm', 'l_readiness', 'p_canary', 'a_ledger_any', 'a_ledger_order']
- [payments/why] `can we bump the interpreter to the latest release?` expected ['d_py312'] got ['p_migrations', 'p_canary']
- [payments/mistake] `I'm launching SEPA instant, should it be on for everyone right away?` expected ['p_feature_flags'] got ∅
- [payments/abstain] `the rib floats away in the first step because nothing holds it until contact closes` expected ∅ got ['D-0062', 'd_amount_minor', 'P-0034', 'd_idem', 'l_double_charge']
- [payments/abstain] `how many neighbouring windows does the model look at?` expected ∅ got ['l_too_many_conn', 'P-0009', 'L-0052']
- [payments/abstain] `why did our early accuracy numbers drop so much later?` expected ∅ got ['D-0059', 'L-0044', 'p_migrations', 'd_idem_store']
- [payments/abstain] `is the stress at the bracket corner radius mesh-independent, and at what element size?` expected ∅ got ['d_pool', 'd_mtls']
- [payments/abstain] `can recordings from the same person be in both training and evaluation?` expected ∅ got ['P-0019', 'D-0028', 'p_contract', 'L-0056', 'd_idem_store']
- [payments/abstain] `do we drop noisy segments caused by the subject moving?` expected ∅ got ['p_migrations', 'd_idem_store']
- [payments/abstain] `the light-sleep stage is almost never predicted` expected ∅ got ['p_no_pan_logs', 'P-0053', 'p_testcontainers', 'L-0022']
- [payments/abstain] `I'm adding steel with density 7850 to the shaft modal model` expected ∅ got ['l_migration_lock']
- [payments/abstain] `I'm coarsening the mesh around the hole in the hinge arm to speed things up, anything to watch?` expected ∅ got ['D-0020', 'l_flaky_time', 'l_too_many_conn', 'L-0023', 'd_mtls']
- [payments/abstain] `what's the order of evaluations on the second dataset?` expected ∅ got ['d_rate_limit', 'a_ledger_order', 'a_ledger_any', 'P-0027', 'l_retry_storm']
- [payments/abstain] `why not ordinary second-order tets where the bolt head presses on the bracket?` expected ∅ got ['d_rate_limit', 'a_ledger_order', 'a_ledger_any']
- [payments/abstain] `how much awake time around the night do we keep now?` expected ∅ got ['l_flaky_time', 'D-0020']
- [payments/abstain] `anything to do before I send a big job to the cluster queue?` expected ∅ got ['a_ledger_any', 'l_readiness', 'p_canary', 'a_ledger_order']
- [payments/abstain] `what brick elements does HA-2 use and what keeps them from zero-energy modes?` expected ∅ got ['p_migrations']
- [payments/abstain] `how should I call a new load step so the scripts pick it up?` expected ∅ got ['p_feature_flags', 'l_too_many_conn', 'P-0011', 'P-0014', 'P-0017', 'P-0020']
- [payments/abstain] `how do we make sure a number in the paper can be traced back to code?` expected ∅ got ['l_flaky_time', 'd_amount_minor', 'd_sqla2', 'l_oom']
- [payments/abstain] `which tetrahedral formulation do we mesh the rounded corners of BRK-C with?` expected ∅ got ['d_mtls', 'L-0023']
- [payments/abstain] `the solver warns the stiffness matrix is not positive definite at the pump flange seal` expected ∅ got ['d_idem_store', 'l_migration_lock', 'd_py312', 'p_errors', 'D-0020', 'D-0023']
- [payments/abstain] `how did we treat wake periods in the very first preprocessing version?` expected ∅ got ['P-0034', 'D-0062']
- [payments/abstain] `suggest a name for my new puppy` expected ∅ got ['p_feature_flags', 'd_sqla2', 'p_migrations', 'd_pagination', 'd_pool']
- [research/why] `can recordings from the same person be in both training and evaluation?` expected ['d_split'] got ['V-0018', 'l_dataloader', 'V-0032', 'V-0038', 'V-0026', 'V-0005']
- [research/mistake] `I'm doing a random 80/20 shuffle of the 30-second windows for the split` expected ['d_split'] got ['a_epoch', 'l_leak', 'D-0021']
- [research/history] `how did we treat wake periods in the very first preprocessing version?` expected ['d_trim_wake_old'] got ['d_trim_wake', 'd_eval_shhs', 'P-0022']
- [research/fact] `which electrode derivation feeds the network?` expected ['a_channel'] got ∅
- [research/fact] `the second cohort has a different sampling frequency, what do we do?` expected ['d_shhs_resample'] got ['a_epoch', 'p_figures', 'l_n1', 'd_eval_shhs']
- [research/fact] `what score does our attention-based baseline reach on held-out subjects?` expected ['v_run17'] got ['D-0030', 'D-0017', 'l_leak', 'V-0035']
- [research/conflict] `do we need more than one electrode for good stage classification?` expected ['a_single_channel', 'v_run23'] got ['p_figures', 'a_artifact', 'd_compute', 'd_shhs_resample']
- [research/mistake] `can I put the result of my one training run in the paper table?` expected ['p_seeds'] got ['d_compute', 'V-0018', 'P-0042', 'l_dataloader', 'V-0007', 'V-0031']
- [research/fact] `which metric should lead the results section?` expected ['p_macro_f1'] got ['P-0006', 'P-0009', 'P-0012', 'P-0015', 'P-0018', 'P-0021']
- [research/fact] `what's the order of evaluations on the second dataset?` expected ['d_eval_shhs'] got ['a_epoch']

</details>


### Knowledge benchmark — 2026-12-19 · split `test`

551 notes in 3 projects · 24 answerable questions (19 worded mostly differently from the note) · 26 abstain

| arm | recall | precision | MRR | abstain | mistake avoided | current ok | stale leak | conflict warned | recall (low overlap) | tokens/pack | p50 ms |
|---|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 0.71 | 0.25 | 0.61 | 0.39 | 0.73 | – | – | 1.00 | 0.68 | 204 | 2.70 |
| bm25+ppr | 0.71 | 0.23 | 0.59 | 0.39 | 0.73 | – | – | 1.00 | 0.68 | 181 | 3.50 |

Recall by question type (bm25+ppr): fact 0.62 (n=8), why 1.00 (n=3), history 0.00 (n=1), conflict 1.00 (n=1), mistake 0.73 (n=11)

<details><summary>misses (bm25+ppr, 23)</summary>

- [fea/history] `what bolt preload did the gearbox cover use before the leak?` expected ['d_cover_preload_old'] got ['d_cover_preload', 'l_cover_gasket', 'L-0019', 'A-0035']
- [fea/abstain] `a client hammering us with instant retries took the database down` expected ∅ got ['D-0013', 'D-0019', 'D-0031', 'D-0040', 'D-0034', 'D-0037']
- [fea/abstain] `what happens to a booking job if the worker pod is OOM-killed halfway?` expected ∅ got ['l_quota', 'p_scratch', 'D-0012']
- [fea/abstain] `what hardware and batch configuration do training runs use?` expected ∅ got ['l_surrogate_extrap', 'd_surrogate', 'd_hinge_elem']
- [fea/abstain] `can we bump the interpreter to the latest release?` expected ∅ got ['d_solver_version']
- [fea/abstain] `how do we make sure a number in the paper can be traced back to code?` expected ∅ got ['d_clamp_mat', 'V-0022']
- [fea/abstain] `worker containers die with exit code 137 at the end of the month` expected ∅ got ['A-0036', 'V-0005', 'V-0032', 'V-0008', 'V-0014', 'V-0011']
- [fea/abstain] `why did our early accuracy numbers drop so much later?` expected ∅ got ['P-0008', 'P-0011', 'P-0014', 'P-0017', 'P-0020', 'P-0023']
- [fea/abstain] `can I put the result of my one training run in the paper table?` expected ∅ got ['l_surrogate_extrap', 'p_scratch', 'p_datacheck', 'p_mesh_quality', 'l_quota']
- [payments/fact] `how do internal services authenticate each other?` expected ['d_mtls'] got ['D-0049', 'd_py312', 'd_rate_limit']
- [payments/mistake] `we saw bad gateway errors right after each rollout` expected ['l_readiness'] got ['L-0052', 'p_canary', 'd_rate_limit', 'P-0011']
- [payments/fact] `how are money values represented in requests?` expected ['d_amount_minor'] got ['d_rate_limit', 'P-0039', 'l_retry_storm']
- [payments/mistake] `I'm launching SEPA instant, should it be on for everyone right away?` expected ['p_feature_flags'] got ∅
- [payments/abstain] `is the stress at the bracket corner radius mesh-independent, and at what element size?` expected ∅ got ['d_pool', 'd_mtls']
- [payments/abstain] `how do we make sure a number in the paper can be traced back to code?` expected ∅ got ['d_amount_minor', 'l_flaky_time', 'd_sqla2', 'l_oom']
- [payments/abstain] `which tetrahedral formulation do we mesh the rounded corners of BRK-C with?` expected ∅ got ['d_mtls', 'L-0023']
- [research/mistake] `I'm doing a random 80/20 shuffle of the 30-second windows for the split` expected ['d_split'] got ['a_epoch', 'l_leak', 'D-0021']
- [research/fact] `how much does performance drop on the other cohort without adaptation?` expected ['v_shhs_zero'] got ['d_eval_shhs', 'P-0008', 'V-0021']
- [research/abstain] `I'm coarsening the mesh around the hole in the hinge arm to speed things up, anything to watch?` expected ∅ got ['d_compute', 'V-0024', 'd_trim_wake', 'P-0007', 'L-0026', 'D-0028']
- [research/abstain] `the clamp input deck fails on submit saying it can't find the material` expected ∅ got ['L-0026', 'P-0005', 'V-0010']
- [research/abstain] `a client hammering us with instant retries took the database down` expected ∅ got ['D-0023', 'D-0026', 'D-0020', 'D-0032', 'D-0029', 'D-0035']
- [research/abstain] `how do we explore many rib gauge combinations without running every simulation?` expected ∅ got ['P-0008', 'd_eval_shhs', 'V-0021']
- [research/abstain] `is the stress at the bracket corner radius mesh-independent, and at what element size?` expected ∅ got ['d_compute', 'V-0015', 'L-0023']

</details>


### Knowledge benchmark — 2026-12-19 · split `test`

551 notes in 3 projects · 24 answerable questions (19 worded mostly differently from the note) · 26 abstain

| arm | recall | precision | MRR | abstain | mistake avoided | current ok | stale leak | conflict warned | recall (low overlap) | tokens/pack | p50 ms |
|---|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 0.71 | 0.25 | 0.61 | 0.39 | 0.73 | – | – | 1.00 | 0.68 | 204 | 2.50 |
| local | 0.75 | 0.23 | 0.66 | 0.39 | 0.73 | – | – | 1.00 | 0.74 | 220 | 8.10 |
| local+ppr | 0.75 | 0.22 | 0.64 | 0.39 | 0.73 | – | – | 1.00 | 0.74 | 193 | 8.90 |

Recall by question type (local+ppr): fact 0.75 (n=8), why 1.00 (n=3), history 0.00 (n=1), conflict 1.00 (n=1), mistake 0.73 (n=11)

<details><summary>misses (local+ppr, 22)</summary>

- [fea/history] `what bolt preload did the gearbox cover use before the leak?` expected ['d_cover_preload_old'] got ['d_cover_preload', 'l_cover_gasket', 'A-0035', 'L-0019', 'D-0014']
- [fea/abstain] `a client hammering us with instant retries took the database down` expected ∅ got ['D-0013', 'D-0019', 'D-0031', 'D-0040', 'D-0034', 'D-0037']
- [fea/abstain] `what happens to a booking job if the worker pod is OOM-killed halfway?` expected ∅ got ['l_quota', 'p_scratch', 'D-0012']
- [fea/abstain] `what hardware and batch configuration do training runs use?` expected ∅ got ['l_surrogate_extrap', 'd_surrogate', 'd_hinge_elem']
- [fea/abstain] `can we bump the interpreter to the latest release?` expected ∅ got ['d_solver_version']
- [fea/abstain] `how do we make sure a number in the paper can be traced back to code?` expected ∅ got ['P-0033', 'P-0024', 'P-0036', 'P-0027', 'd_clamp_mat', 'V-0022']
- [fea/abstain] `worker containers die with exit code 137 at the end of the month` expected ∅ got ['A-0036', 'V-0005', 'V-0032', 'V-0008', 'V-0014', 'V-0011']
- [fea/abstain] `why did our early accuracy numbers drop so much later?` expected ∅ got ['P-0008', 'P-0011', 'P-0014', 'P-0017', 'P-0020', 'P-0023']
- [fea/abstain] `can I put the result of my one training run in the paper table?` expected ∅ got ['l_surrogate_extrap', 'p_scratch', 'p_datacheck', 'p_mesh_quality', 'l_quota']
- [payments/fact] `how do internal services authenticate each other?` expected ['d_mtls'] got ['D-0049', 'd_py312', 'd_rate_limit']
- [payments/mistake] `we saw bad gateway errors right after each rollout` expected ['l_readiness'] got ['L-0019', 'L-0059', 'L-0053', 'L-0042', 'L-0020', 'P-0011']
- [payments/mistake] `I'm launching SEPA instant, should it be on for everyone right away?` expected ['p_feature_flags'] got ∅
- [payments/abstain] `is the stress at the bracket corner radius mesh-independent, and at what element size?` expected ∅ got ['d_pool', 'd_mtls']
- [payments/abstain] `how do we make sure a number in the paper can be traced back to code?` expected ∅ got ['d_amount_minor', 'l_flaky_time', 'P-0037', 'P-0022', 'P-0040', 'd_sqla2']
- [payments/abstain] `which tetrahedral formulation do we mesh the rounded corners of BRK-C with?` expected ∅ got ['d_mtls', 'L-0023']
- [research/mistake] `I'm doing a random 80/20 shuffle of the 30-second windows for the split` expected ['d_split'] got ['a_epoch', 'l_leak', 'D-0021']
- [research/fact] `how much does performance drop on the other cohort without adaptation?` expected ['v_shhs_zero'] got ['d_eval_shhs', 'P-0008', 'V-0021']
- [research/abstain] `I'm coarsening the mesh around the hole in the hinge arm to speed things up, anything to watch?` expected ∅ got ['d_compute', 'V-0024', 'd_trim_wake', 'P-0007', 'L-0026', 'D-0028']
- [research/abstain] `the clamp input deck fails on submit saying it can't find the material` expected ∅ got ['L-0026', 'P-0005']
- [research/abstain] `a client hammering us with instant retries took the database down` expected ∅ got ['D-0023', 'D-0026', 'D-0020', 'D-0032', 'D-0029', 'D-0035']
- [research/abstain] `how do we explore many rib gauge combinations without running every simulation?` expected ∅ got ['d_eval_shhs', 'P-0008', 'V-0021']
- [research/abstain] `is the stress at the bracket corner radius mesh-independent, and at what element size?` expected ∅ got ['d_compute', 'V-0015', 'L-0023']

</details>

