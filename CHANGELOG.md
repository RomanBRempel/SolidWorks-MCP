# Changelog

All notable changes to this project are documented here. This project follows
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed (rbr 1.19.1) - Flow: finish conditions reach the solver; continue reports success; fingerprints steady
Verified live on SOLIDWORKS Flow Simulation 2025 SP3 (2026-12-08, a scratch box part).

- `flow_set_finish`: the EFD API hands out a COPY of the calculation control options; they are
  now applied back (`IProject.ApplyCalculationControlOptions`), else the solver file kept the old
  conditions. A goal's `UseInConvergence` takes effect at once. Read back from a fresh copy.
- `flow_continue`: `Solve3` answers False on a continued run that went well (the solver ran with
  `/continue` to the new limit); success is now judged by the iterations, and the answer gives
  `resumed` {iterations_from, iterations_to}.
- Fingerprints: Flow writes `ConvergenceOptions/LocalSAR_*` (adaptive refinement per local mesh,
  all off, with per-project UUIDs) only when it meshes, so a project with a local mesh changed
  its settings and mesh fingerprints between set-up and solve. While all of them are off they now
  read as the empty lists Flow writes before meshing; fingerprints of projects without a local
  mesh, and of ones taken before meshing, are unchanged.
- `flow_local_mesh_set` and `flow_delete_item` (1.18.0) checked live: box, levels and channel
  switch reach the solver file; a deleted local mesh is gone from it.

### Added (rbr 1.19.0) - Flow: when the solver stops, and going on from the present results
Unit-tested; run live in 1.19.1, which fixes two things found there.

- `flow_set_finish(rule, travels, iterations, cpu_s, goals_convergence, analysis_window_travels,
  goals, drop)`: sets the finish conditions through the EFD API (`IFinishingConditions`) and which
  goals count for convergence (`IGoal.UseInConvergence`), then has Flow write the solver's settings
  file and holds it against what was asked (`verified`, `differences`). Only what is given changes.
  With rule `all` every condition must hold, so a travels limit acts as a minimum. A goal's
  criterion (auto % or a value) has no API setter: it is read, not written.
- `flow_continue`: goes on solving from the present results (no new mesh, `TakePrevResults`) until
  the finish conditions hold; it runs and is recorded as `flow_solve` is.
- The solver file's finish conditions are read into a case's extras (`finish`); they were already
  part of the settings fingerprint.

### Added (rbr 1.18.0) - Flow: change or delete a local mesh; the gap of a manual mesh in flow_info
- `flow_local_mesh_set(name, box_m, level, fluid_level, solid_level, partial_level, channels)`:
  changes an existing local mesh in place (NIK: the item's level parameters, `SetCuboid`) and holds
  it against the solver's settings file, as `flow_add_local_mesh` does.
- `flow_delete_item(name)`: deletes a local mesh, boundary condition or goal by name (`IFeature.Delete`).
- `flow_info` reads the minimum gap from the classic API as well: NIK lists it only in the
  automatic mode, so a manual mesh with a gap showed "automatic". It also gives `automatic_mesh`.

### Fixed (rbr 1.17.1) - Flow: the domain's face conditions read in the right order; symmetry named
- `ComputationalDomainSidesBCTypes` lists the faces in pairs per axis (xmin, xmax, ymin, ymax,
  zmin, zmax), not in the order of `ComputationalDomainSize`: symmetry set in the GUI on X min and
  X max reads "2 2 0 0 0 0". `domain_bc` had shown the second X face as ymin. Code 2 is now named
  `symmetry`. Fingerprints are unchanged (they hash the raw entry).

### Added (rbr 1.17.0) - Flow: the global mesh's refinement and cell counts written; a mesh-only run
Verified with unit tests and live on SOLIDWORKS Flow Simulation 2025 SP3 (2026-12-08, a scratch box part).

- `flow_mesh_set` now WRITES the global mesh's cell counts (`cells` [nx, ny, nz]) and refinement
  settings (`refinement`: CaptureLevel, CellPerGap, MaxThinChannelRefinementLevel,
  ToleranceCriteriaRefinementLevel, CurvatureRefinementCriteria, EnableThinChannelRefinement, the
  refine-all switches and levels, the channel thickness limits) when the mesh is manual, through
  Flow's EFD API (`IGlobalMeshSettings.GetParameter(efdParameterType).SetValue`, late bound from
  the running object table, no type library registration needed). Each value is read back from
  the API and from the solver's settings file. An automatic mesh derives these from the level
  again whenever the level changes, so there they are held, not written (`not_written`).
  The solver file's CurvatureRefinementCriteria is 2 (1 - cos angle) of the angle the API takes.
- No API writes a control plane (its cell count and ratio): NIK, the classic API and the EFD API
  were searched; the planes stay held and come with the project or template a project is made from.
- `flow_solve(mesh_only=True)`: builds the mesh and stops (NIK `CreateMesh2`); the answer gives
  `cells`, `cells_fluid`, `cells_solid` from the mesher's report (`<n>.cpt.stdout`; its active
  volumes are what the solve's report calls Fluid and Solid cells). Nothing is recorded.

### Added (rbr 1.16.0) - Flow: a local mesh on a box; domain face conditions and local meshes in cases
Verified with unit tests and live on SOLIDWORKS Flow Simulation 2025 SP3 (2026-12-07, a scratch box part).

- `flow_add_local_mesh(box_m, level, name, fluid_level, solid_level, partial_level, channels)`: a
  local mesh on a box of model coordinates (NIK: a local-mesh item, its levels of refining cells,
  `ITopologyBasedFeature.SetCuboid`). Flow 2025 answers SetCuboid with an error code (0 = done),
  not the VARIANT_BOOL the help names. The solver's settings file is read back: the box (its
  ExcelParameter types 1260..1265) and the levels are held against what was asked (`verified`,
  `differences`). A new local mesh refines fluid and partial cells; its solid-cell switch is off
  and no NIK parameter turns it on, so a solid level is reported, not taken.
- Cases and fingerprints: the domain's face conditions (`ComputationalDomainSidesBCTypes`, e.g.
  symmetry) and the local meshes join the mesh fingerprint when a project has them; a case lists
  them (`domain_bc`, `local_meshes`). Runs without either keep their fingerprints (checked on 81
  settings files of earlier runs). `flow_mesh_get` shows both.
- `flow_create_from_case`: a project made from a template gets the case's local meshes it did
  not bring (`local_meshes_added`); a clone carries them as it carries everything.
- `create_project` no longer removes a template's local meshes when it clears items bound to
  another model's faces.

### Added (rbr 1.15.0) - plans: many tool calls in one (sw_batch), the document in one read (sw_context), tools in scripts
Verified with unit tests (pure, on fake tools) and live on SolidWorks 2025 SP3 (2026-12-07, 62
documents open) through the whole server in a separate process (`tests/test_rbr_batch_live.py`,
`scripts/batch_live_check.py`, `scripts/batch_benchmark.py`). No existing tool changed its signature.

- `sw_batch(steps, doc, on_error, defer_rebuild, return, dry_run, wait_s)` (`rbr/plan.py`,
  `rbr/jpath.py`, `rbr/toolbox.py`): up to 100 steps `{id, tool, args, when}` run in order as
  ONE guarded call on the COM thread. A step is the registered tool itself - the same
  validation, guard, journal line and change report as a separate call. `$id.path` in args
  takes a value from an earlier step's result (a JMESPath subset; `${id.path}` inside a text,
  `$$` for a dollar); a reference to a later or unknown step, an unknown tool or argument, a
  nested sw_batch are refused before anything runs. `when` skips a step. `return` names what
  comes back per step; the reply is `{ok, result, errors, timings_ms, rebuild_errors,
  truncated}` within 30 KB, without `return` each step's status only.
- `defer_rebuild` (default on): the view and the feature tree stay off for the whole plan and
  come back in `finally` (reply `ui.restored`). Consecutive parameter steps (set_dimension[s],
  set_global[s], link_dimension[s]) run as one set_dimensions / set_globals / link_dimensions
  call - one rebuild, the full all-or-nothing check; refused, they run one by one. A tool's own
  rebuild is not held back: its checks read the geometry the rebuild makes (tried and measured:
  set_dimensions found the old value and undid the change).
- `on_error='rollback'`: a file, not the undo stack. A saved, unchanged document is reloaded
  from its file; one with unsaved changes gets a copy saved aside, then the plan's features,
  equations, dimension values, names and suppression states are undone and the result is
  compared with the fingerprint taken before (features, equations, mass properties). Documents
  the plan created or opened are closed. `rollback.verified` says whether it matched; when not,
  `differences` and the kept `copy` are named. Files a step wrote (exports, saves) are listed
  in `not_undone`.
- Dialogs: the plan watches for a modal SolidWorks dialog itself. One that can be cancelled
  (Cancel / Close, or a lone OK) is dismissed and fails its step with the dialog's text; a real
  question (Yes / No) answers DIALOG_BLOCKING with the job id - dialog_respond, then get_job.
- `dry_run=True`: tools, argument schemas, references, the document, the features and
  dimensions named are checked; the model is not touched.
- A plan runs as a job: past 15 s (`SWMCP_BATCH_SYNC_S`) the reply is `{job_id, progress}`; one
  holding flow_solve / run_fem / export / make_drawing / rebuild_chain steps answers `{job_id}`
  at once (`wait_s=N` waits in the call instead, up to 50 s).
- `sw_context(include, max_items)` (`rbr/snapshot.py`): type and path, configurations, feature
  tree (name, type, suppressed, error), named dimensions, globals and equations, bodies (name,
  volume, box), mass / centre of mass / material, components, external references - one read
  without activating or freezing the document; `truncated` gives the full counts.
- Scripts: `tools.<name>(**args)` in run_script calls a server tool as a function (loops and
  conditions around them; a failing tool raises, `tools.call(name, check=False, ...)` returns
  the refusal); only the script's `result` and prints come back.
- Measured, the ten-step acceptance plan (new part, sketch, boss, hole, pattern, fillet,
  set_dimensions, rebuild, mass properties, STEP), three runs: one by one 10.1-11.2 s, as a
  plan 8.0-8.5 s to the reply (ratio 0.71-0.79); the same part both ways (features, volume
  27376.615 mm3, area, one solid in the STEP). The target of a half is NOT met there: 6.5 s of
  the plan is SolidWorks' own work inside the steps (NewDocument 1.2 s, InsertSketch 0.55 s
  each, ...), and the whole scenario holds 0.25 s of rebuilds. Eight set_dimension steps: 3.55 s
  and 8 rebuilds one by one, 0.72 s and 1 rebuild as a plan (ratio 0.20).
- Guard: a call made inside a guarded call (a step, a tool called by a script) skips the
  cross-process lock, the stale-flag sweep and the load note, and claims a document once.

### Fixed (rbr 1.14.1) - O-60: rebuild_chain did not update derived parts
- A part file stores the full path of the part it is derived from. Made on another PC, or
  synced to another drive letter or folder, that path leads nowhere; SolidWorks then finds
  the source by its name, but rebuild_chain matched by the stored path only. Such parts
  never entered the chain, or were skipped as "references broken", and stayed as they were
  on disk. Reproduced live: master -> A -> B moved to another folder: A was rebuilt, B kept
  its old volume. In a real project folder 16 of 134 derived-part references stored a path
  on another drive. Now a stored path that does not exist is matched by file name - beside
  the referencing part first, else the only scanned file of that name; several candidates
  keep the stored path. The answer lists those parts in `relinked`. After the fix, B is
  rebuilt and saved (live test `tests/test_rbr_chain_live.py`).
- `save_bodies` / `derive_part` refuse a part loaded without a window: SaveToFile3 on it
  killed SolidWorks (access violation, then heap corruption) instead of failing.
- `load_hidden` (insert_component, rebuild_chain, open_part(visible=False)) no longer fails
  when the server's current document was closed meanwhile.

### Added (rbr 1.14.0) - safe files on a synced drive, a complete run registry, GDI, batch globals, guided lofts
Verified with unit tests (pure, synthetic) and live on SolidWorks 2025 SP3 (2026-11-23) through
the session in a separate process (`tests/test_rbr_s36_live.py`).

- Every file the server writes (result.json, the run registry, case files, the templates
  manifest, folder claims, reservations and locks, job records, the owners and lock-holder
  files, saved scripts, PNG renders, the BOM CSV) goes through `rbr/safefile.py`: written to
  a local temporary file, copied beside the target under a part name, checked by length and
  SHA-256, renamed onto the target and checked again; a torn copy is made again, a file a
  sync client holds is waited for. The target is the old file or the new one, never half.
  (The journal and the reference store stay append-only local files.)
- The solver's files are read whatever follows their content: the progress / summary file
  `<n>.info.json` (NUL padding, the tail of a longer older version) by taking the first JSON
  value; the registry CSV by skipping NULs and lines of another width. Before, such a tail made
  `read_info` answer `{}` silently - the cause of registry lines without cells and iterations.
- Run registry: `case`, `cells` and `iterations` are always filled. Cells and iterations come
  from `<n>.info.json` (read up to six times while it is being written), else from the
  plain-text `<n>.info`, the iterations at last from `Goals.DAT` (`size_source` in result.json
  says which). A solve without a case is matched against the case files by fingerprint
  (`yes (fingerprint)` / `mesh only (fingerprint)`), else `case` is `none` and `comparable`
  `n/a`. A new registry row rewrites the file safely and drops a garbage tail.
- GDI: a document window is refused from 80 % of the GDI quota (was 92 %;
  `SWMCP_GDI_REFUSE_PCT` overrides). `open_part` / `open_assembly(path, visible=False)` and
  `open_doc(path, visible=False)` in a script load a native file without a window (measured:
  +0 GDI objects, against +238 into a window and +40 kept for good after closing it; mass
  properties of a hidden part hold about 160 until it is closed). Upstream 0.20.0 makes the
  current document SolidWorks' active one before every writing tool, which gave a windowless
  document a window (measured: +443 GDI objects for a cylinder and a dimension); such a
  document is now neither activated nor stilled. Without a window dimensions, equations,
  suppression and reading work (a dimension change: +0 GDI objects); a sketch does not
  (SolidWorks: 'Could not create line segment'), and the failing call says so and names
  visible=True. `allow_large` (upstream: imports over 30 MB) passes through the ordinary open.
- A script that fails with `rollback_on_error=True` closes the documents it opened that have
  no unsaved changes and makes the document current before current again; ones with unsaved
  changes are named and left open.
- `set_globals({name: value | expression})` and `link_dimensions({dimension: expression})`:
  many equations with ONE rebuild, all or nothing; expressions may use the batch's own names.
- `loft_boss(sketches, guides, closed, merge, name, guide_influence)`: a boss loft through
  existing sketches along guide curves (InsertProtrusionBlend2). Measured: with one guide,
  influence 'next_guide' and 'global' leave the shape as without it (the feature lists the
  guide all the same), 'next_sharp' (the default) and 'next_edge' follow it.
- `rays(..., component=name)` in a script: rays against an assembly component's part, points,
  directions and hits in assembly space; the transform's matrix convention is checked against
  SolidWorks' own MultiplyTransform on every call (`rbr/xform.py`).
- `flow_create_from_case(template=...)`: a template given explicitly is used even when the
  document has the case's source project (the clone route took a project whose hidden mesh
  switches had drifted again: even base mesh, thin-channel level 5 - refused before meshing).
  `scripts/cfd_regression.py --template NAME` makes its projects that way; so run, the
  regression passed 20/20 (cells equal, settings and mesh fingerprints equal, averaged goals
  within the private tolerance of the reference and of each other).

### Added (rbr 1.13.0) - reproducible Flow runs: the whole mesh, cases, fingerprints, folder guard, leak guard
Verified on a live SolidWorks 2025 SP3 + Flow Simulation 2025 (2026-11-21) through
the real server object in a separate process, on file copies in a sandbox; unit
tests are pure and synthetic. What was measured first, because it decided the design:

- Level, minimum gap and domain are NOT the whole mesh. Two projects equal in all
  three differed in the solver's settings file in the control planes' stretch
  ratios (stretched towards the domain against even) and in the thin-channel
  refinement level - and a force goal moved by several percent.
- No Flow API writes those, and none reads them from the project: NIK lists two
  mesh parameters in the automatic mode (level, gap); the classic add-in API's
  GlobalMeshSettings.GetParameter answers E_FAIL for every parameter type, in the
  automatic and in the manual mode. They follow from switches of the automatic
  mesh that a project inherits from the project it was cloned from or the template
  it was created from. Writing the domain, the gap or the level (NIK or classic)
  does not change them.
- Flow writes the solver's settings file on demand, without meshing
  (UpdateConfigAndDataFiles, ~3 s): that file is the ground truth and is what the
  new tools read and compare.
- The solver is not bit-repeatable in parallel: the same project solved twice gave
  identical goal histories for the first iterations and then drifted apart; the
  goals' LAST values differed by about half a percent (the goal still swings when
  the convergence criterion stops the run, and the last value samples a random
  phase), their AVERAGED values by a few hundredths of a percent. Runs are
  compared by `averaged`.
- Flow numbers a new project's folder from a counter kept in the document and
  skips numbers whose folder exists; a file copy of a model keeps pointing at the
  original's folders, and two PCs sharing a synced folder take the same number.
- The classic CopyParameters(project) does carry the hidden switches from one
  project to another, also across documents - but the target then moves into
  another project folder, and deleting it emptied that folder. Not used.

New and changed:

- flow_mesh_get(prepare=True): the active project's whole mesh - live from the
  add-in (automatic / manual, gap and whether it is on, domain, the base mesh as
  intervals between control planes with cell counts and ratios) and as the solver
  gets it (cells per axis, control planes: points, cells, ratios; refinement
  levels; gap, wall, domain), with fingerprints of the settings and of the mesh.
- flow_mesh_set(spec): writes what an API writes - level, gap (also switching it
  on and off through the classic API, which NIK cannot), domain, automatic /
  manual (manual keeps the present mesh when the free stream changes) - then reads
  the solver file back and HOLDS the rest of the specification (the `solver` block
  of flow_mesh_get or a case's `mesh` block): a difference is an error naming each
  place and saying how to get it right.
- Cases. flow_case_from_project(name, results_dir=...) writes a case file: every
  solver setting of a reference run that is not a name, an id or a path, the
  readable mesh / conditions / goals, fingerprints, and what the run gave (cells,
  each goal's last and averaged value). From a finished run's folder it needs no
  document and writes nothing there. A case is never overwritten (the error names
  the next version). flow_create_from_case(case, name, alpha_deg | velocity_mps)
  makes a project by cloning the case's reference project when the document has
  it (a file copy of a model that still holds it does), else from the case's
  shared template; sets the free stream; has Flow write the solver file and holds
  EVERY setting against the case - at the case's own free stream also the derived
  base mesh, plane by plane. A project that differs is removed and the differences
  are listed.
- flow_solve(case=..., force=False, cpus=None): with a case the settings are held
  against it before any meshing, and a difference refuses the solve in seconds.
  After a solve, result.json is written into the project's folder (settings / mesh
  / geometry fingerprints, cells, iterations, each goal's last, averaged, min, max,
  delta; the case verdict; solver, CAD and server versions, computer, cores) and a
  line is appended to the run registry (CSV, append-only).
- flow_compare(run_a, run_b, force=False): two finished runs, no SolidWorks.
  Different ways of calculating are refused with the list of differing settings
  (force compares anyway, with a warning); another free stream alone is not a
  difference (the base mesh derived from it is left out, even against stretched
  is not). Goal deltas by last and by averaged value, and lift / drag / moment
  coefficients when the private settings give the reduction parameters.
- Folder guard. flow_solve and flow_delete refuse when the project's folder holds
  the calculation of another model, another project or another computer (the
  solver's own files say whose), or carries another PC's claim; flow_create_project
  and flow_clone write a claim into the new folder, take a lock file beside the
  model while they work, and refuse a new project whose folder already holds
  someone's calculation. With `flow_folder_slot: "k/M"` in the private settings a
  PC takes only folder numbers n with n % M == k (placeholders are made before and
  removed after), so two PCs creating at the same moment get different folders.
- Templates from one shared folder. With `templates_dir` in the private settings
  flow_create_project takes a template from there only and checks its MD5 against
  templates_manifest.json; a PC-local template needs allow_local=True and is
  reported. flow_template_record enters a template into the manifest.
  server_health.flow_setup: which private keys are set (never their values), the
  shared templates against the manifest, cores, the folder slot.
- Private settings (rbr/private.py): one JSON file outside the repository
  (%LOCALAPPDATA%\solidworks-mcp\private, or SWMCP_PRIVATE_DIR) with templates_dir,
  cases_dir, runs_registry, sandbox_dir, compare_runs_dir, flow_folder_slot,
  reference {...} and leak_denylist. Tools name a missing key, never a value.
- Leak guard (rbr/leak.py, .githooks, a CI workflow, Docs/LEAK_GUARD.md): commits,
  commit messages and PR text are scanned for the private denylist and for generic
  classes (user-profile paths, drive paths with Cyrillic folders, e-mail
  addresses); findings are reported as file:line and kind, never the text.
  get_journal(sanitized=True) replaces the same in what goes into a report.
- scripts/cfd_regression.py: the local acceptance run - a copy of the reference
  model, a project from the case, solved twice; cells, goals against the reference
  by last and by averaged value, repeat against repeat. Everything about the
  reference comes from the private settings. scripts/cfd_grid_convergence.py: three
  mesh levels of the case, Richardson extrapolation of the coefficients.

Not done, and why: a project's hidden mesh switches cannot be repaired in place
(no API; see above) - the way is a clone of a project that has them or a template
made from one in Flow's own dialog (there is no API to save a template). The
add-in is loaded by the Flow tools when it is off (LoadAddIn) - written from the
documentation, not exercised (the add-in was on).

### Fixed (rbr 1.12.1) - flow_create_project from a template made on another model
Found the day after 1.12.0 with a template saved from a real project, checked live
on SolidWorks 2025 SP3 + Flow Simulation 2025 (9 checks) except where said.
- A template carries the minimum gap size (a project made from one saved with a
  10 mm gap has the gap parameter and takes a new value) - and also the goals
  and boundary conditions of its source project, bound to that model's faces.
  On another model the new project did not rebuild ("cannot find the bodies this
  item refers to"): flow_create_project failed and left the half-made project in
  the document, active. Now the items that hold no geometry of this model are
  removed and listed (template_items_removed) and the project is rebuilt again.
  This removal is covered by unit tests with stand-in objects only: the
  template that showed the failure was replaced by a clean one before the fix
  could be run against it.
- A project that cannot be finished (an internal-flow template on a solid body)
  is removed again and the project that was active before is re-activated; the
  error gives Flow's reason and says the document is as it was (live).

### Added / Fixed (rbr 1.12.0) - Flow off the COM thread, one COM typing for scripts, sketch_move, chains
Verified on a live SolidWorks 2025 SP3 + Flow Simulation 2025 (2026-11-20), each
with a scenario run through the real FastMCP server object from a separate
process: Flow 37 + 14 checks, COM typing 29 + 6, sketch_move 27, chain and static
body 30 + 7 (the second figures: on a real 0.86 M cell model and while its
solve was running).
- flow_solve no longer holds SolidWorks. The solve ran as a job ON the COM
  thread, which waited for the Flow worker process: for the 20-25 minutes of a
  1.3 M cell run every other call answered "SolidWorks is busy". SolidWorks
  itself was never busy - measured during a solve: 6-70 ms per API call, a part
  built in another document. Now the document is saved and Flow's questions are
  switched off on the COM thread (solve_begin), the worker is waited for on a
  thread of its own (jobs.submit_thread), and the questions come back when it
  ends. Other tools, other documents included, work meanwhile.
- flow_status(job_id=None): state, phase, iteration, travels, cells, every
  goal's current value / progress / delta / criteria, percent, CPU time left -
  read from the solver's own <n>.info.json in the project folder, no SolidWorks
  call. server_health lists the running solves (flow_solves).
- Computational domain: flow_create_project / flow_set_conditions / flow_clone
  take domain_m ({'x': [min, max], ...} or six numbers); flow_info reports it.
  The access violation that kept the domain "automatic only" (2026-11-02) did
  not reproduce on the same build; the domain is read and set in a worker call
  of its own, so a crash there costs that one answer.
- Minimum gap size: min_gap_mm is set where the project has it switched on (a
  cloned project, a template made with it); the Flow API has no way to switch
  it on, and the refusal says how to get such a template.
- Projects: flow_activate(name), flow_clone(name, new_name, velocity_mps, ...)
  (the next angle of attack in one call), flow_delete(name) (the first project
  left becomes active).
- Mesh level: flow_create_project(mesh_level=5) - a template's own level is no
  longer used silently (an external-air template left at 3 gave a lift 25 %
  low). flow_info shows mesh_level, min_gap_mm, domain_m, the project folder
  and the last run's cells and iterations.
- run_script: one behaviour for every COM object (rbr/typed.py). Objects the
  type library only calls IDispatch (swApp.ActiveDoc, items of GetParents /
  GetFaces / GetComponents, GetSpecificFeature2) arrived late-bound: a method
  without arguments ran when merely named (doc.GetTitle was the string), and
  Select4 / SelectByID2 / Save3 / OpenDoc6 refused plain arguments with "type
  mismatch" - so the same line worked on one object and failed on the next.
  Every object a script touches is now a typed.Auto: a member is resolved by
  name over the type library's interfaces (the object is asked by
  QueryInterface which of them it supports) and called early-bound; results
  are wrapped the same way. Methods take parentheses, out-parameters return a
  tuple - or fill the VARIANT(VT_BYREF) a late-bound style call passes. A
  member of another interface of the same object is found too
  (model.GetBodies2 on a part). Objects that are not SolidWorks' own - an
  add-in's API from swApp.GetAddInObject (Flow, SolidCAM) - support none of
  those interfaces and keep late binding, so scripts written against them run
  unchanged (checked with a saved Flow sampling script). New helpers:
  suppress(names, on), save(), open_doc(path); select(obj) takes one object.
- sketch_move(sketch, delta_mm | target_mm, filter, anchor, break_relations):
  moves sketch geometry as ONE Move Entities operation and compares every point
  before and after. SetCoords per point moved a constrained rectangle 14 mm for
  7. Geometry placed by dimensions is moved by releasing the driving dimensions
  for the move and locking them at what they measure then; a shortfall (a
  relation to the origin, a dimension set by an equation) puts the sketch back
  and names the cause.
- rebuild_chain(root, folder, save, close_opened, dry_run): finds the parts
  derived from root - through any number of levels - from the files on disk
  (GetDocumentDependencies2), and rebuilds and saves them sources first,
  loading each without a window and activating nothing; returns every body's
  volume before and after and the seconds each part took. A part whose links
  to the chain are broken (a static copy) is skipped; a part that came out
  unchanged is not rewritten; the document in front stays in front.
- export_static_body(body, path, suppress, unsuppress): a body as a part file
  with no link back, in one call; features are switched for the moment and the
  source part is left exactly as it was (checked: suppression states and body
  volumes).
- get_job(job_id, wait_s): waits up to wait_s (capped at the reply window) for
  the job to finish. It had no way to wait at all, and a job of another server
  process could not be waited for.
- Fixed: a script queued behind another one was silently dropped when its
  synchronous wait ran out before its turn (asyncio.wait_for cancelled the
  job's future, and the COM worker skips a cancelled job).
- Fixed: the name of a sketch a failed script had left open was read through
  the wrong interface and came out as a transform matrix.

### Fixed (rbr 1.11.0) - SolidWorks running out of GDI objects and crashing
Verified on a live SolidWorks 2025 SP3 with `scripts/live_crash_scenario.py` (a
cube, two assemblies of 70 components, 6 tree folders each, ReorderComponents,
CloseAllDocuments inside a script: one document window, +222..288 GDI objects
for 70 inserts, the same SolidWorks process at the end) and
`scripts/live_crash_extras.py` (the GDI refusal with the limit lowered,
document windows, tree_folder on an existing folder, a message box raised
inside a COM call). Not verifiable without crashing SolidWorks: the 'SolidWorks
crashed' report (fakes only).
- Cause of the crashes of 2026-11-18/19: insert_component opened every inserted
  file in a document window of its own and nothing closed them. A window costs
  SLDWORKS.exe about 250 GDI objects (measured on SW 2025 SP3; a file loaded
  without a window costs 0, a file opened into a window and closed leaves 37-45
  behind), Windows allows a process 10 000 and SolidWorks starts with 2 000.
  At the limit: 'the requested resource is unavailable' message boxes,
  AddComponent5 failing with 61704, then a crash in mfc140u <-
  uiBaseView_c::setupDC. Windows logs it as a GDIObjectLeak report (Windows
  Error Reporting, event 1001), not as Application Error 1000.
- insert_component loads the component's file with DocumentVisible(False): no
  window, 0 GDI objects, the assembly stays active; a refusal of AddComponent5
  is an error naming it, not a fault; the assembly is rebuilt after the
  transform.
- server_health reports sldworks_gui (GDI objects against the quota) and warns
  past 70%; new_part / open_part / new_assembly / open_assembly are refused past
  92%; heavy calls carry the document-count and GDI warnings;
  close_hidden_documents(windows=True) closes saved document windows too.
- run_script: model / active / part / asm / ext / fm / selmgr are looked up when
  read, so they follow the script through closing, reloading and opening
  documents (they were a snapshot: after CloseAllDocuments the helpers died with
  RPC_E_DISCONNECTED). A stale object of the script's own is explained as such
  and is no longer counted as a SolidWorks fault. A script that calls
  CloseAllDocuments is refused before it runs while documents with unsaved
  changes this server did not make, or documents of another server process, are
  open.
- New tool tree_folder(name, components) (and tree_folder / tree_folders in
  scripts): fills a FeatureManager folder the way that works -
  InsertFeatureTreeFolder2(2) with the components selected, ReorderComponents
  with where 3 for an existing folder - and reads the result back from the
  folder and the tree control. (InsertFeatureTreeFolder2(1) makes an empty
  folder; ReorderComponents with where 1 or 2 answers True and leaves the
  components next to the folder; MoveToFolder is for features.) Found by the
  live run: the tree control writes a status mark before the name ('(f) Folder
  1'), so the folder was looked for by its bare text, never found, and the
  tree check skipped in silence - the item is now matched by the feature
  behind it; and the components are resolved from one listing of the assembly
  instead of one per name (ten of 70 components: 4.7 s -> 1.7 s).
- Reading a dialog no longer takes COM away from the thread that reads it.
  pythoncom.CoInitialize() is a no-op on the thread that imported pythoncom
  first and CoUninitialize() is not: the MSAA reader (since 1.10.0) and
  sw_instances bracketed their work with the two, which tore that thread's
  apartment down - every COM object it held answered 0x800401FD 'object is not
  connected to server' afterwards. The server's session lives on another
  thread and was spared; a script or test doing both on one thread lost its
  SolidWorks session. rbr/apartment.py counts through ole32 and leaves the
  thread as it found it.
- dialog_list and DIALOG_BLOCKING replies carry text_source ('msaa' / 'uia')
  as documented.
- A SolidWorks that is gone is reported as such: the error names the process,
  the last call before it and what SolidWorks' own journal recorded (crash
  stack, resource messages) instead of 'operation unavailable'; after a restart
  the next reply carries `solidworks_lost` once.
- Dialogs: the text of a drawn dialog is read through UI Automation when MSAA
  gives nothing; dialog_list and DIALOG_BLOCKING replies are written to the
  journal; dialogs are looked for in the running SolidWorks when the remembered
  process is dead.

### Added (rbr 1.10.0)
- Working mid-tree: edit_context(freeze_to, rollback_before, end) puts the
  freeze bar and the rollback bar round the features being edited (a
  205-feature part: set_dimension 8.5 s -> 3.5-3.7 s); "the feature just
  created" is looked up above the rollback bar, so new features get the names
  given; save_part is refused while features are rolled back. Rolling back
  before a feature that absorbed a sketch is accepted (the bar lands before
  the sketch).
- Pictures without a window: screenshot renders off-screen from the display
  tessellation (mode, document, bodies, width, height) and returns the image in
  the reply; section_screenshot; section_profile gives a section's exact
  contours with the wall thickness per segment.
- Checked changes: every building tool reports `change` (volume per body
  before / after, faces, whats_wrong, new under-defined sketches) and takes
  expect={...} with automatic removal when it is not met; cuts, bosses, holes
  and sweeps take bodies=[...] (Feature Scope).
- add_sketch3d, sweep_cut, sweep_boss: a channel or a rod along a route in the
  existing body, the bend radius and the diameter as dimensions.
- read_sketches (many sketches, no sketch opened, no rebuild), set_dimensions
  (many dimensions, one rebuild).
- find_faces / find_edges: entities by description with expect=<count>, and
  `ref` - a short name ('ref:' + 12 hex) of SolidWorks' persistent reference
  (360-420 bytes each, kept in <home>/refs.jsonl), taken by every tool that
  takes a face or an edge, upstream's *_on_face tools, add_fillet / add_chamfer
  and list_edges included.
- Sketches placed from the model: datum_x / datum_y on sketch_rect,
  sketch_circles and add_sketch (an edge, a planar face seen edge-on, a
  vertex); fully_define_sketch (origin dimensions moved to datums under their
  names, the rest by SolidWorks' Fully Define Sketch); add_dimension;
  sketch_fillet.
- run_script(rollback_on_error): False keeps the finished steps and answers
  `kept`; the default undoes exactly what the script created - features told
  apart by IFeature.GetID, so a renamed feature is not deleted - and restores
  equations it added or changed; a sketch left open is closed.
- derive_part (Insert into New Part with a live external reference),
  list_external_refs, update_external_refs.
- Dialogs: a call that runs into a modal SolidWorks dialog answers
  DIALOG_BLOCKING after ~3 s with the dialog's text (read through MSAA: the
  message boxes are TaskDialogs) and buttons; dialog_list, dialog_respond. The
  interrupted call goes on when the dialog is answered.
- server_health: lock_holder is asked of the mutex (null when idle), owners
  holds live server processes only (owners.json is pruned), the document
  warning says how many close_hidden_documents would close;
  close_hidden_documents(dry_run); opening a document past 30 open ones
  carries a hint.
- sw_instances: the running SolidWorks processes with their memory and the
  one the server holds, with a warning when there is more than one - only one
  SolidWorks runs on a machine, a second instance is never started (the answer
  to "a separate instance for the server" is no). SWMCP_SW_PID attaches to
  one process by its id (running object table "SolidWorks_PID_<pid>") while a
  stray one is still open.
- api_search: methods, properties and constants of the installed SolidWorks
  type libraries with their parameters.
- sketch_offset_chain takes a hollow contour loop by loop (outline in, holes
  out); the cavity tools, find_*, section_profile, the batch and sketch tools,
  body_box, insert_component and new_assembly are in the run_script namespace.

### Changed (rbr 1.10.0)
- release_ui keeps CommandInProgress set while it walks the open documents
  and clears it at the end: 12.3 s -> 0.7 s with 56 documents open (it runs on
  the first call of every server process and after a refused call that left
  the UI switched off).
- A refused call no longer rebuilds when nothing was added, and releases the
  UI of every document only when something is still switched off.
- The history is read without a QueryInterface per feature (0.85 s -> 0.1 s
  per walk on 222 features); the freeze bar's pseudo-feature is left out of it.
- rename_body says why SolidWorks kept the old name (a name of a feature in
  the body's own history is not taken).
- A job's record is written to its file before memory shows it finished.

### Added
- rbr 1.8.0, multibody parts: body_properties (mass, volume, area, centre, box,
  material per body), rename_body, show_bodies, delete_bodies (delete/keep),
  move_copy_body (InsertMoveCopyBody2's angles turn about Z, Y, X in that
  order, and a turn drops the shift of the same feature: turn and shift are
  two features; moved bodies get their names back), set_feature_scope (a cut
  or boss acting on some bodies only), save_bodies (SaveToFile3) and
  insert_part (InsertPart3, new bodies renamed apart). A material per body
  cannot be set through the API: SetMaterialProperty answers NoError and
  changes nothing.
- rbr 1.8.0, SolidCAM through its automation API 2.0 (scautom2.dll), in the
  user's one SolidWorks: solidcam_status, solidcam_zero (coordinate system on
  the top face at the bottom-left corner), solidcam_new_part (SolidCAM's Part
  Data panel then waits for the user to pick that zero), solidcam_open,
  solidcam_add_zero, solidcam_stock, solidcam_add_operation (from operation
  templates), solidcam_calculate, solidcam_gcode (reads the program back and
  warns when it does not cut), solidcam_save, solidcam_close. The old
  scautom.dll API crashed the server process and is not used.

### Added (1.7.0)
- rbr 1.7.0, a cavity that follows a curved skin: sketch_intersection
  (plane x faces/body -> sketch curves; SolidWorks' 2D IntersectCurves
  creates nothing, so it goes through Sketch3DIntersections in a helper 3D
  sketch and Convert Entities), sketch_trim_region (trim to a box, close
  with lines on its sides: one contour), sketch_offset_chain (closed chain
  offset with its side checked, original to construction), split_line_project
  (InsertSplitLineProject wants the sketch at selection mark 4, the faces at
  mark 1), loft_cut (InsertCutBlend over existing sketches, guides optional)
  and cut_offset_from_surface (end condition 5, also on a split-line patch).
  extrude_toward / cut_toward's functions take offset_mm with up_to too.
  A refused offset-from-surface end names the faces the profile meets
  (one face must cover it).

### Changed
- Read-only tools now run with CommandInProgress set (restored after), like
  modifying calls always did. The flag makes out-of-process COM calls ~100x
  faster, and the heavy reads make thousands of them per call: the journal
  shows list_features at 16-21 s, read_sketch 12-19 s, list_equations up to
  35 s with the flag skipped. A live A/B on a 93-feature part: the same
  per-feature walk took 4.1 s without the flag and 0.3 s with it. The
  snapshot and UI freeze stay skipped.
- The rbr tests take a mutex of their own instead of the live server's
  `Local\solidworks-mcp-rbr`: a test run during a long real call (an
  hour-long flow_solve) waited 30 s per guarded test and overwrote the
  server's lock.json holder record.

### Fixed
- A failed call's rollback deleted each new feature with what it absorbed,
  so a sketch that existed before the call went too when the call's new
  feature had consumed it (a split line made from a person's sketch, then a
  refused cut in the same call). Such a feature is now deleted alone and the
  sketch handed back; new absorbed features go in a second pass.
- add_sketch, sketch_circles and sketch_rect anchored a zero coordinate to
  the sketch's (0, 0), but SolidWorks ties origin relations and dimensions
  to the projected model origin: on a plane that does not contain the model
  origin, a point given at u = 0 (or v = 0) was pulled to that projection.
  "At zero" now means "at the projected origin" in all three.
- Losing SolidWorks no longer wedges the server until a restart. A current
  document closed behind the server's back (in SolidWorks itself, or by a
  script) is dropped, so the next tool says "no active document" instead of
  answering every call with a raw COM error. A link that dies *during* a
  call (SolidWorks closed or restarted) reattaches to the running instance
  and says what happened and what to retry; "no such interface" now counts
  as a dead link alongside the RPC errors. A dead sub-object (a face
  consumed by a rebuild) with the link fine still rolls back as before.
- "The interface is unknown" (RPC_S_UNKNOWN_IF) counts as a dead link too:
  after a SolidWorks restart the old link answered calls with that raw COM
  error instead of reattaching (journal 2026-11-02/03), as does its
  did-not-execute twin RPC_S_CALL_FAILED_DNE. And a read-only tool that
  loses the link mid-call now answers with the same readable reattach
  message as a modifying one, not a raw COM error.

## [0.21.0] — 2026-11-18

### Changed
- A tool call that had to make its document SOLIDWORKS' active one (to
  sketch, add a feature, export or take a screenshot while another document
  was in front) brings that other document back to the front when it is done,
  also when the call failed. A person or another session working in the same
  SOLIDWORKS finds the window they were in. A call whose document was in front
  already switches nothing. `activate_document` keeps its document in front,
  as asked; `new_part`, `open_part` and the like leave the new document in front.

## [0.20.0] — 2026-11-13

### Changed
- Tools that only read the current document (list_features, list_dimensions,
  read_sketch, list_equations, list_faces, list_edges, list_bodies,
  get_mass_properties, get_bounding_box, check_printability, list_components,
  check_interference, measure_distance, get_assembly_bounding_box) no longer
  make it SOLIDWORKS' active document first. A person or another session
  working in the same SOLIDWORKS keeps the window they are in. Sketching,
  features, exports and screenshots still activate it.
  `measure_distance` to an axis does too: it draws a temporary sketch line.
  The history snapshot every tool call takes, to undo a failed call, reads
  without activating too: it brought the part to the front on every call.
  A read still keeps its document's view still while it works, the guard
  against SOLIDWORKS 2026 SP4.0's random crash in its user interface.

### Fixed
- `make_drawing` could not place the isometric view on a SOLIDWORKS in
  another language: it asked for the view named `*Isometric`, which a
  French SOLIDWORKS calls `*Isométrique`. It now picks the standard view
  that looks isometric, whatever its name.

## [0.19.0] — 2026-11-04

### Changed
- The guide shows how to make features follow each other: tie a hole to
  its block with an equation, so it stays centred or a fixed distance from
  an edge when the block grows.

### Added
- `add_hole_on_face(..., from_edges=True)` and `add_boss_on_face(...,
  from_edges=True)` dimension the centre from the face's nearest straight
  edges instead of the origin, so the hole or boss keeps its distance to
  them when the part changes, as a person would draw it. `measured_from`
  names the edges.

## [0.18.0] — 2026-11-03

### Changed
- The Z-up template message and the README say how to get Y-up parts:
  choosing Y-up in the New Document dialog is not used for parts made
  through the API, so save a Y-up part as a part template and set that
  file as the default part template.
- The connect-time instructions gain a "Design intent" section: plan the
  feature tree first, change a shape where it is made instead of stacking
  bodies and cuts at the end of the tree, extrude details up to the surface
  they meet, stop and say so when an operation is missing or refused, and
  measure what a hand calculation cannot judge.

### Added
- `loft_sketches(sketches)` lofts through closed sketches on any planes,
  in order (add_plane, then add_sketch on it, or a person's sketches), so a
  loft can run in any direction; add_lofted_solid stacks only along +Z.
- `reorder_feature` moves the reference planes and axes a feature is
  built on along with it (`moved_along`): a plane made at the end of the
  tree would not move earlier, because the axis and plane it stood on came
  after the place.

### Fixed
- `slice_mesh` failed with "No running SolidWorks found" while SolidWorks
  was gone, though it only reads an STL or 3MF. It now runs without
  SolidWorks.

## [0.17.0] — 2026-10-28

### Added
- `check_printability` finds where a print starts in the air, also where
  no face leans past the overhang limit. `islands`: a point, edge or patch
  lower than all around it with nothing beneath (a V's point between
  steep sides). `unsupported_edges`: stretches of an edge the material
  rises from with air right below, such as the ends of a chamfered pad's
  edge that rests on a tube only in the middle. Each comes with its
  height above the bed, where it is and its faces.
- `list_dimensions(contains=...)` keeps the dimensions whose name or
  feature holds the text: on a part of hundreds of features the full list
  was too long to read back.
- `cut_profile_through_plane` and `add_extruded_profile_on_plane` also
  take the points as [u, v] in the plane's own frame, as `add_sketch` does.
- `add_shell` opens several faces at once: a list of directions and
  list_faces indexes (`["+z", "#5"]`). Shell before cutting openings: a
  shell after them puts a wall along every cut edge.
- `replace_component(name, path)` puts another file in a component's
  place, keeping its position and, where they find their faces, its mates.
  `list_components` gives a component that shows no geometry a `problem`:
  a part made anew under the same path vanished from its assembly.
- `set_dimension` names the features that fail since the change in
  `broken_features` (a later cut now off the part, a split whose bodies
  moved), with their error.

### Fixed
- [u, v] points given where [x, y, z] were expected took SolidWorks down.
  The points' shape is now checked before any sketch opens.
- The wall-thickness check of `check_printability` could run past the
  120 s a call may take (24064 rays took 151 s on a small part), and the
  agent got no result. It now stops after a minute with the rays spread
  over all faces, and `rays` says how many it measured.
- A STEP, IGES or Parasolid import over 30 MB is refused unless
  `allow_large=True`: a 77 MB STEP ran past the 2 minutes a call may take
  and kept SolidWorks busy, with popups.

## [0.16.3] — 2026-10-27

### Fixed
- `set_material` refused the English material names ('6061 Alloy', 'AISI
  1020') on a SolidWorks in another language, whose database names its
  materials in that language. An English name is now found there by its
  material id, which is the same in every language; the localized name
  still works too. A name that is not found gets the closest names in
  the error.

## [0.16.2] — 2026-10-27

### Fixed
- `screenshot` saved a blank, all-white image (about 1 kB) while it
  reported success, since 0.16.0: the view kept still against the
  SOLIDWORKS 2026 SP4.0 crash was stilled again just before the picture
  was written. The view now draws for the whole screenshot; every other
  tool stays still. A test now checks that the picture holds the part.

## [0.16.1] — 2026-10-15

### Changed
- A part from a Z-up template (an option since SOLIDWORKS 2025) is refused
  with a message that names the Z-up template and how to make new parts
  Y-up, instead of "The part has no front plane ... Is its template
  unusual?". The tools build in SolidWorks' standard Y-up frame.

### Fixed
- The `add_swept_profile` docs gave the profile's axes wrong: on the Right
  plane u runs along world -Z and v along +Y, not +Y and +Z. An
  off-centre profile landed elsewhere than the docs said; a test now pins
  where it lands.

## [0.16.0] — 2026-10-10

### Fixed
- SOLIDWORKS 2026 SP4.0 crashed at random while a tool sketched, mostly at
  the first sketch (an access violation in its user interface, slduiu.dll).
  Every tool call now keeps SolidWorks' window still while it works: no
  view, feature tree or sketch redraws until it is done, together with
  CommandInProgress. In hundreds of tool calls since, it did not crash. The
  selftest runs its checks the same way.
- With a part template that holds its planes in another order, every part
  came out turned and the tools that look for a face by direction missed
  it. The Front, Top and Right planes are now found by where they lie, not
  by their place in the tree.

## [0.15.0] — 2026-10-09

### Added
- `add_chamfer(angle_deg=60, from_face="-z")` chamfers at another angle than
  45 degrees: the distance runs along the named face and the angle is
  measured from it, round an arc too (a cone). SolidWorks picks one of an
  edge's two faces by itself; the chamfer is checked and turned round when
  it took the other.
- `set_appearance(rgb, transparency, component)` colours the current part,
  or one component in an assembly (the part file keeps its own colour), and
  makes it see-through or solid again.

### Fixed
- An assembly left editing one of its parts (a double click in SolidWorks)
  showed every other component see-through, and `insert_component` failed
  with "AddComponent5 returned None". Every tool now edits the assembly as a
  whole again first.
- A fillet refused on an edge that "fails even alone" said nothing about how
  large a round would fit; the refusal now names the largest radius each
  such edge takes (to 0.01 mm), found by trial.

## [0.14.0] — 2026-10-09

### Added
- `reorder_feature(name, before)` moves a feature, with its sketch, before
  another one: a boss added last fills the holes cut before it, and moved
  before them it is cut through again. It refuses, naming the feature it
  depends on, when that would come after it.
- `delete_feature(dry_run=True)` lists what a delete would take along
  (`would_delete`) and leaves the part as it is.
- `extrude_sketch(up_to="@x,y,z")` ends on the face through that point. Up
  to next fails when a side of the profile lies on a face of the part (a
  strip against a boss); its refusal now says so and names a point on the
  face ahead to end on instead.
- An angle mate's dimension turns its joint below 0 in `set_dimension`,
  `check_motion` and `swept_region`: -30 is 30 the other way from 0. Past
  180 it already turned on; a joint of -35..115 needs no face pair picked
  to keep it inside 0..180 any more.

### Changed
- STL exports keep the part's or assembly's own coordinates, also one file
  per component, where SolidWorks moved them into positive space; the
  result names the `frame`. A mesh measured back now lines up with the
  model, and slicers place the part on the bed anyway.

### Fixed
- `delete_feature` named only the features built directly on the one to
  delete, while `with_children=True` also took what was built on those; the
  refusal now names everything that goes.
- A STEP import that SolidWorks refused ("error 1") could leave the parts it
  had made open, hidden and unsaved; a failed or refused import now closes
  every document it opened.
- SolidWorks now and then ignores a dimension's new value at random (about
  1 in 25 on a fresh part), so `set_dimension` refused a plain value and
  `check_motion` stopped at a step. The value is now written once more when
  the old one reads back; a value SolidWorks refuses is still refused.

## [0.13.0] — 2026-10-06

### Added
- `add_mate` picks a face by a point on it, `"@x,y,z"` in the component's own
  coordinates: a hole by a point on its wall, whatever the face numbers.
- A part inside a sub-assembly by its path, such as `"Leg-1/Thigh-1"`, in
  every assembly tool; a joint inside one steps as `"D1@Angle1@Leg-1"`.
- `add_fillet(tangent_propagation=True)` carries a round on along the edges
  that run on smoothly from the given ones, as SolidWorks does by default.

### Fixed
- An equation replaced in place that used a variable added below it made the
  Equations folder warn, and a new value of the variable took two rebuilds:
  SolidWorks solved the equations as listed. `set_equations` now lets
  SolidWorks order them; `list_equations` reports `automatic_solve_order`.
- `set_dimension` on a point's coordinate from the origin: -5 put the point
  across the origin but read back 5, "not applied", and a later 3 kept it on
  that side, at -3, reported as applied. A coordinate now takes its sign;
  any other length below 0 is refused, the part as it was.
- A component's face numbers could come in another order after a mate, and
  `add_mate` took the wrong faces; they are now ordered by part, type, centre
  and area.
- `check_motion` stepped a joint while a mate was broken, a concentric mate
  on a hole made again, and the part slid off its axis. It and
  `swept_region` now refuse and name the mate; `list_components` also flags a
  mate that lost a face without an error from SolidWorks, and `rebuild` of an
  assembly names such mates in `mate_errors`.
- `set_dimension` answered ok with `applied: false` when SolidWorks ignored
  the value: an equation drives the dimension, or a size of 0, which also left
  its sketch "invalid solution". It now refuses with the reason (naming the
  equation) and puts the old value back.
- The distance to a whole sub-assembly, in `measure_distance` and in
  `check_motion(distances=...)`, failed: it is measured through its parts.
- `check_motion` on a joint inside a sub-assembly said nothing moved.
- A fillet edge that ends where it runs on into another tangentially, such as
  round a fillet, was refused as failing "even alone", with no reason; the
  refusal now says that it rounds with `tangent_propagation=True`. A single
  refused edge is looked into too.

## [0.12.0] — 2026-10-06

### Added
- `delete_feature` names the equations it leaves broken
  (`broken_equations`); `with_equations=True` deletes them along, keeping
  the global variables.
- `set_material(name, density_kg_m3=...)` assigns a material SolidWorks
  does not have, such as TPU, by its density. The part shows it by name and
  keeps it when opened elsewhere; SolidWorks' material settings stay as they
  were.
- `screenshot(from_dir=[x, y, z])` looks from any direction, such as from
  behind and below, which no standard view shows; the model's +y stays up.
- `extrude_sketch(up_to="next")` extrudes up to the next face of the part:
  a post into a curved wall ends on its shape and follows it when the wall
  changes, where no single depth fits.
- `swept_region` outlines what a component covers in a plane while a joint
  moves through its range, with a margin, in the coordinates of the part to
  cut from: an ordered outline per region, ready for a spline.

### Changed
- `screenshot` leaves reference planes and axes out, so they do not cut
  through the shape; `show_planes=True` keeps them.

### Fixed
- `screenshot` no longer offers .bmp, which SolidWorks did not write.
- `make_drawing` left its drawing open in SolidWorks, and with it the part
  after `close_part`: it closed the drawing by the title it had before it
  was saved.
- `add_hole_wizard` picked its face as seen on screen, so in another view
  (a screenshot leaves one behind) the hole failed with "has no position
  sketch to define", or silently went into the face seen first there. It
  now picks the face straight along its normal, whatever the view.
- `add_hole_wizard` at a point off the face, for instance inside an earlier
  hole's countersink, now says so, and by how much.
- `screenshot(zoom_mm=...)` in any view but the front zoomed onto another
  region, or showed only the background: the region is now turned into the
  view first.
- `add_mate` refused a coincident or distance mate on a slanted face that is
  not symmetric ("gives 0.0158 mm instead of 0 mm"): it measured from the
  face's box centre, which lies off such a face's plane.
- `add_sketch` refused concentric arcs whose chords share one bisector, a bent
  slot, as "under- or over-defined": their ends barely held the shared centre,
  and SolidWorks saw it free. A radius holds it now.
- After SolidWorks was restarted, every call failed with "the RPC server is
  unavailable" until the MCP server was restarted too. It now attaches to the
  running SolidWorks by itself.
- `check_printability(min_wall_mm=...)` on a part with curved faces could hang
  SolidWorks: the long slivers of their facets got samples by the square of
  their length, over a million rays in one batch. They now get as many as
  their size needs, at most 100 000 in all.
- `check_printability(min_wall_mm=...)` read the hollow side of a curved wall
  as 0.001 mm thin: it now measures to where a ray leaves the material.

## [0.11.0] — 2026-10-05

### Added
- `set_equation` replaces the equation that sets the same name, a global
  variable (in any case) or a dimension, instead of refusing it.
  `set_equations` takes a list with one rebuild at the end; a refused one
  undoes the list. `list_equations` lists them and marks the ones left
  broken by a deleted feature; `delete_equation` removes one. Their results
  name the features that fail to rebuild (`failing_features`).
- `{"arc": [u, v], "center": [u, v]}` in `add_sketch`: an arc round a given
  centre, the short way.
- `list_documents` and `activate_document`: back to an open document by its
  title, also a new one that was never saved.
- `delete_component` removes a component from an assembly, with its mates.
- `delete_mate` and `suppress_mate`; `add_mate` returns the new mate's name
  (`mate`).
- `check_motion` lists the components that moved (`moving`) and fails when
  nothing moves: the mate it steps holds nothing any more.
- `export(..., per_component=True)` writes an assembly's STL as one file per
  component; every export lists its `files`.
- `list_edges` takes `face`, `feature`, `within_mm` and `min_length_mm`, and
  gives every edge's length.
- `add_fillet(skip_shorter_mm=...)` leaves out short edges. A refused fillet
  names the edges that do not fit and offers the ones that round together.
- Profiles up to 60 points are dimensioned point by point (24 before).
- Feature and mate errors come with their cause in words.

### Changed
- Tool calls run with SolidWorks' CommandInProgress set, which makes its COM
  calls up to a hundred times faster: `list_edges` on 144 edges took 18 s,
  now 0.6 s.
- An assembly exported to STL is one file, whatever SolidWorks' own setting
  says (with one file per component the expected file never appeared).

### Fixed
- Holes and discs placed just off an axis snapped onto it: SolidWorks' sketch
  inference moved a hole 0.75 mm below the x axis onto the axis, and its
  sketch got no y dimension. Circles are now drawn without inference.
- `add_sketch` refused arcs whose centres lie a hair apart, or a hair off the
  origin ("SolidWorks did not draw the points"): SolidWorks merges points
  closer than a tenth of a micrometre. Such points are one point now, and a
  centre that close to the origin goes onto it, as a relation.
- A part's bounding box hugs its curved faces: SolidWorks' own part box ran
  loose round lofts and splines.

## [0.10.0] — 2026-10-04

### Added
- `add_revolved_profile(axis_mm=[[x1, y1], [x2, y2]])` turns a profile on the
  Front plane about any line in it, not only the Y axis: a hub turned about its
  own centre. The axis ends are dimensions.
- `edges="feature:Boss"` for `add_fillet` and `add_chamfer`: every edge of one
  feature, its top and where it meets the part, for a moulded look.
- `insert_component` takes a `.sldasm` as a sub-assembly, such as a servo
  imported from STEP; `list_faces(component=...)` lists its parts' faces in the
  sub-assembly's frame, each with its part, and `add_mate` mates them.
- `add_plane`: a reference plane at an offset from a plane, or turned about a
  model axis by the right-hand rule, its offset or angle a dimension; it gives
  the plane's origin and axes. `add_extruded_profile_on_plane` extrudes a
  polygon drawn on any plane, such as that one.
- `rotate_deg` and `about_mm` on `add_extruded_profile` and `cut_profile` turn
  the profile about a pivot first: a crank at 150 degrees, notches at +/-60.
- `measure_distance(axis_mm=[[x, y, z], [dx, dy, dz]])`: the distance from a
  component to an endless line, such as a bolt's axis.
- `draft_deg` on `add_extruded_profile` and `add_extruded_profile_on_plane`:
  the walls lean inwards as they rise (negative: outwards); the angle is a
  dimension, `draft`.
- `add_lofted_solid` takes round sections, `{"center_mm": [x, y],
  "diameter_mm": d}`, their centres free to wander: a leg thick at the knee
  and thin at the foot.
- `add_swept_pipe(smooth=True)` runs the pipe along a spline through the
  points; the result gives `path_length_mm`.
- Several bodies in one part: `merge=False` on `add_extruded_profile` and
  `add_extruded_profile_on_plane` keeps a body of its own; `list_bodies` lists
  them; `combine_bodies` adds, subtracts or intersects them; `split_body`
  splits the part along a plane.
- `add_fillet(radii_at_mm=[[x, y, z, r], ...])`: a variable fillet. Its radius
  runs straight from one edge end to the other, and each end's radius is a
  dimension, listed in `vertex_radii`.
- `add_full_round`: rounds a rib's top off between its two closest opposite
  sides, as on a moulded part.
- `list_edges` gives each edge's ends (`ends_mm`).
- `add_sketch`: a sketch of lines, arcs (through a point, or flowing on from
  the segment before) and splines on any plane, fully defined. Segments that
  meet smoothly get tangent relations and the rest is dimensioned from the
  origin, so a changed dimension keeps the shape's flow. `extrude_sketch` and
  `cut_sketch` build on it. A radius of half an edge, which polygon corners
  refuse, is a pair of tangent arcs here.

### Fixed
- `add_lofted_solid` starts every profile at its first vertex. SolidWorks
  started each at the corner nearest the origin, which twisted a loft whose
  profiles lie off-centre.

## [0.9.0] — 2026-10-03

### Added
- `screenshot` takes a `view` (`front`, `back`, `left`, `right`, `top`,
  `bottom` or `iso`) and `zoom_mm`, the corners of a region to fill the image,
  to judge a detail.
- `measure_distance`: the smallest distance between two components, or from a
  component to a point, with the nearest point and whether the point lies in
  the material. 0 means they touch or overlap.
- `add_mirror` and `cut_profile_through_plane` take the name of any plane in
  the part (`plane="Plane1"`), such as one a person made; an unknown name lists
  the planes there are.
- `read_sketch` reads a sketch back in model coordinates: its lines, arcs,
  circles and splines, its dimensions and whether it is fully defined.
  `extrude_sketch` and `cut_sketch` build on an existing sketch by name, such as
  one a person drew; it keeps its own dimensions and relations.
- `add_mate` takes `concentric` (two cylindrical faces: a pin in a hole, a
  hinge) and `angle` (`angle_deg`), and a face by its `list_faces(component=...)`
  index, `"#5"`. A distance or angle mate returns its dimension, so a joint
  angle is one number for `set_dimension`. A refused mate is removed again,
  naming the mate it contradicts; `list_components` lists the mates.
- `check_motion` steps a joint through its range and gives per step the
  overlapping pairs and the distances between chosen pairs, with each pair's
  smallest distance and the angle where it occurs.
- `cut_offset_pocket` pockets a face and leaves a rim along its outline, arcs
  and splines included: the recessed web of an I-beam, a tray, or a frame when
  cut through. The rim and the depth are dimensions.
- `cut_profile_through_plane(keep_inside=True)` cuts away everything outside
  the profile: extrude a front view, cut a side view this way, and the part is
  the shape both views agree on.
- `check_printability(up, overhang_deg, min_wall_mm)`: for a print direction,
  the faces that overhang more than the limit (area, worst lean, centre; the
  faces on the bed excluded), the bed contact and the print height; with
  `min_wall_mm` also the walls thinner than that, measured through the
  material from points spread over every face.
- `make_drawing(path)`: a 2D drawing of the part as PDF, or as an editable
  .slddrw: front, top and right views in first angle projection plus an
  isometric view on A4, with the model's own dimensions, each shown once.

### Changed
- Corner radii whose arcs would meet (R10 on a 20 mm edge) are still refused,
  as SolidWorks merges such arcs, but the error now points at `add_disc` for a
  circle and `add_extruded_slot` for round ends.

### Fixed
- The bounding box of a turned component was SolidWorks' turned outer box, too
  big for a round or slanted part (a 20 mm disc turned 45 degrees came out
  28.3 mm wide). `list_components`, `set_component_transform` and
  `get_assembly_bounding_box` now give each part's own extent. Sub-assemblies
  are boxed by their parts; a lightweight component is refused, as its geometry
  is not loaded.
- `set_dimension` wrote an angle as millimetres: 180 degrees landed as 0.18
  radians, about 10 degrees. An angle (a revolve, an angle mate) now takes
  degrees, and the result's keys end in `_deg`.

## [0.8.0] — 2026-10-03

### Added
- `add_disc` takes a centre (`x_mm`, `y_mm`), its position two dimensions;
  until now a disc could only sit on the origin.
- `edges="+z:outline"` for `add_fillet` and `add_chamfer`: the outer edges of a
  face, without the edges of holes and pockets inside it.
- `list_faces` gives a cylindrical face's axis, radius and a point on the axis
  (a hole's centre), and lists a component's faces in its own frame with
  `component`, so a hole circle on an imported part can be read off.
- `close_part` without a current document closes SolidWorks' active one, as
  long as that has no unsaved changes (closing never asks, so they would be
  lost). `get_status` names the server's version.
- `add_extruded_slot`: a stadium (rounded tab, lug or link) from one point to
  another, with the half-round ends centred on the points themselves.

### Fixed
- Every sketch was refused ("SolidWorks refused a horizontal relation") in a
  part that `open_part` returned while it was already open behind another
  document: it became the server's current part without becoming SolidWorks'
  active document. Tools now bring the current document to the front first,
  which also covers a window switched by hand in SolidWorks.
- A failed tool call left its sketch in the tree, where it also counted in the
  bounding box. Every call now runs guarded: when it fails, whatever it added
  to the current part is removed again.

## [0.7.0] — 2026-10-02

### Added
- `corner_radii_mm` on `add_extruded_profile`, `cut_profile`,
  `add_extruded_profile_on_face`, `cut_profile_on_face`,
  `cut_profile_through_plane`, `add_revolved_profile` (not on the axis) and
  `add_swept_profile`: round a polygon's corners with real sketch
  fillets, one radius for all corners or one per vertex (0 = sharp). The
  corners keep their dimensions as virtual sharps and equal radii share one
  dimension (`radius`, else `r<i>`), so the profile stays fully defined and
  editable. Until now a rounded outline meant many points, and over 24 points
  a profile is fixed rather than dimensioned. A radius too big for its edges
  is refused before anything is sketched, naming the edge.
- `add_text_on_face`: engrave text into any planar face, or emboss it, for
  labels and version numbers. The text's position is two dimensions and the
  sketch is fully defined; the result gives `text_area_mm2`, since letters have
  no hand calculation. A font that is not installed is refused: Windows would
  quietly draw another one. Text reads upright on the top (+z) and front (-y)
  faces; SolidWorks turns it on the others.
- The selftest checks text and a STEP export and import too (15 checks).
- `open_part` imports STEP, IGES and Parasolid files as a new part, so a
  supplier's model can get holes, pockets and bosses. The result reports the
  solid bodies and mass properties. `open_assembly` imports such assemblies,
  their parts as components in place, ready to list and mate. Each refuses the
  other kind of file and closes it again, components and all.

### Fixed
- `cut_profile` with a depth of 0 or less sketched the profile before refusing,
  leaving a stray sketch in the tree; the depth is checked first now.

## [0.6.0] — 2026-10-02

### Added
- `list_features`, `delete_feature` and `suppress_feature`: work on a part's
  history, also of a part opened from disk. `list_features` gives the features
  in tree order (without SolidWorks' folders, default planes and origin), flags
  the ones that fail to rebuild, and names sketches that are not fully defined.
  `delete_feature` undoes a step together with its sketch, and refuses while
  other features are built on it, naming them, unless `with_children=True`.
  `suppress_feature` keeps the feature and its dimensions; unsuppressing brings
  back what depends on it too, so the two calls round-trip.
- `add_mirror`: mirror features, or the whole body, about the Front, Top or
  Right plane moved `offset_mm`. The copies follow their seeds, and the plane's
  position is a dimension, so an equation can keep it at half the width. Mirror
  was listed as unsupported since 0.1.0 on a wrong diagnosis: the API works, but
  SolidWorks silently builds an empty mirror when the copy lands outside the
  part (a box spans x 0..w, so mirroring about x = 0 misses it). That now fails
  loud and leaves the part as it was.
- `solidworks-mcp --selftest`: checks your installation before you report an
  issue. It prints the SolidWorks release, language, templates and units, then
  runs thirteen checks on small parts and an assembly (holes, fillet, revolve,
  Hole Wizard, thread, material, mirror, delete, STL export), compares each with a hand
  calculation and closes them unsaved. GitHub issue forms for bug and
  compatibility reports ask for its output.

### Changed
- Sketches that are not fully defined are reported as 'Sketch3 (under
  defined)' instead of 'Sketch3 (status 2)'.

### Fixed
- An edge index out of range (`add_fillet` / `add_chamfer` with `edges="12"`)
  was the last error message still in Dutch.

## [0.5.0] — 2026-09-27

### Added
- `add_hole_wizard`: ISO holes from SolidWorks' Hole Wizard, sized by its standard
  tables: clearance (ISO 273 close/normal/loose), counterbore for socket head
  cap screws, countersink for socket countersunk screws, and tapped holes. The
  Hole Wizard only makes cosmetic threads, so `thread="modeled"` drills the ISO
  basic minor diameter and cuts a real, printable thread with the Thread
  feature. The hole lands exactly on the given point (the Hole Wizard itself
  lands ~0.04 mm off) and its position sketch is fully defined.
- `slice_mesh` and `compare_with_mesh`: slice an STL or 3MF (object or build
  frame, component transforms applied) into polygon loops ready to use as
  profiles, and compare the part's cross-sections with it. The part is
  measured in its own frame, not SolidWorks' STL shift to positive space.
- `add_boss_on_face` and `add_extruded_profile_on_face`: grow a round boss
  (standoff, peg) or a polygon pad out of any planar face. Until now all
  material had to start on the Front plane.
- `add_hole_on_face(..., depth_mm)`: blind round holes on any face (heat-set
  inserts, screw pilots) as real circles, so diameter and depth stay editable
  dimensions. The old workaround, a many-sided polygon, is fixed, not dimensioned.
- `list_dimensions`: every dimension in the part with its name, value and unit.

### Changed
- The `*_on_face` tools use the face through the given point, so a pocket floor
  or a step between the outermost and innermost face can be sketched on;
  `:outer` / `:inner` still force the extremes. A point on no face facing that
  way still fails, and the error now lists the levels there are.

## [0.4.0] — 2026-09-26

### Fixed
- Polygon outlines are drawn exactly. SolidWorks' automatic relations snapped a
  nearly horizontal or vertical segment: a middle one silently moved a point,
  a closing one failed with 'Could not create line segment'. Real outlines
  (e.g. sliced from a mesh) are full of such segments.
- `solidworks_mcp.__version__` said 0.2.0 since 0.2.0; it now matches the
  release, and a test keeps it that way.

### Added
- **Fully defined sketches.** Every tool leaves its sketches fully defined, the
  way a designer would: a relation only where the input is exactly horizontal,
  vertical or on the origin, and one dimension from the origin for the rest, so
  nothing moves. Tools return `dimensions` by role (`width@Sketch1`,
  `diameter@Sketch3`, ...) and `fully_defined`; change them with `set_dimension`
  or drive them from a global variable with `set_equation`. Profiles with more
  than 24 points, sweep paths and splines are fixed instead: SolidWorks slows
  down quadratically with the number of dimensions, and such geometry has no
  useful handles. Every integration test now fails on an under-defined sketch,
  and changing a returned dimension gives the hand-calculated volume.
- Modelling guidelines for agents: short connect-time `instructions` (conventions,
  verify-each-step, pitfalls) and the `solidworks://guide` resource with the full
  guide, including how to reverse-engineer a part from a mesh.
- `cut_profile_through_plane`: cut a polygon sketched on the Front, Top or Right
  plane, through all in both directions or a given depth centred on the plane.

## [0.3.0] — 2026-09-25

### Added
- `add_thread`: real, printable ISO metric threads (external on a rod, internal in
  a hole) via SolidWorks' own Thread feature. The size is checked against the
  thread-profile library, because SolidWorks silently cuts a meaningless groove
  for an unknown size. Verified against a hand calculation of the ISO groove.
- `add_rib`: a straight rib / gusset in a plane parallel to the Front plane,
  grown toward a given point until it meets the part. Verified against a hand
  calculation (an L-bracket gusset adds exactly a*b/2 * thickness).

### Changed
- All error messages and script output are English now (they were Dutch).
- The server now starts and lists its tools on any OS, so MCP directories
  (Glama) can introspect it in a Linux container. Off Windows every tool call
  fails loud: SolidWorks still needs Windows. `pywin32` is a Windows-only
  dependency now.

### Fixed
- `add_lofted_solid` left its helper offset planes visible, cluttering every
  screenshot; they are hidden after the loft now.

## [0.2.1] — 2026-09-25

### Fixed
- **Only SOLIDWORKS 2026 could connect**: the typelib version was hard-coded to
  34 (2026), so on any other release the first call failed with "Library not
  registered". The version is now read from the running SolidWorks.
- **Fresh installs crashed on start-up**: `mcp>=1.0` now resolves to mcp 2.x,
  which renamed `FastMCP`. Pinned to `mcp>=1.26,<2` (1.26–1.30 verified).

### Added
- `server.json` for the MCP Registry (`io.github.hjbaard/solidworks-mcp`) and
  PyPI-ready package metadata.

### Changed
- README rewritten: what it does and why, a gallery built by the tools
  themselves, a one-line install via `uvx`, and an honest compatibility note.

### Removed
- `scripts/m6_demo_kamer.py`: it needed private sample parts, so nobody else
  could run it. Assemblies stay covered by `tests/test_assembly.py`.

## [0.2.0] — 2026-09-05

### Added
- **Assemblies (M6)**: `new_assembly`, `open_assembly`, `save_assembly`,
  `insert_component`, `list_components`, `set_component_transform`, `add_mate`
  (coincident / distance / parallel / perpendicular between planar faces),
  `check_interference` and `get_assembly_bounding_box`. `export`, `screenshot`,
  `rebuild`, `get_mass_properties` and `close_part` now serve assemblies too.
- Every placement is verified against the geometry: a written component
  transform is read back and compared, and a mate is measured back after the
  rebuild (perpendicular distance, or the angle between the faces) and rejected
  if it did not deliver what was asked.
- Face selectors take an optional `:inner` suffix (`+y:inner`) to address the
  cavity side of a hollow part.
- `scripts/m6_demo_kamer.py`: assembles a furnished bedroom from three parts and
  asserts the bounding box, the floor contact, a 50 mm distance mate and a
  clash-free interference check.

### Fixed
- **Face selection on hollow parts**: `_planar_face_by_normal` returned whichever
  face the API listed first when several shared the same normal, so on a shelled
  box it could pick the inner face of the opposite wall instead of the outer
  skin. It now picks the extreme along the direction — outermost by default,
  innermost with `:inner`.
- A sketch left open by a rejected on-face point (`add_hole_on_face`,
  `cut_profile_on_face`) broke the *next* operation; the sketch is now always
  closed, and a missing active sketch fails at its own root cause.
- `get_bounding_box` on an assembly returned `null` instead of failing, and
  `IAssemblyDoc.GetBox` reports stale extents until the assembly is rebuilt —
  both now give a live box or a readable error.

## [0.1.0] — 2026-06-26

**First public release — an early, experimental first draft.** It works
end-to-end against SOLIDWORKS 2026 (3DEXPERIENCE R2026x) on the author's machine,
but the API surface and conventions may still change. Treat it as a starting
point, not a stable product.

### Added
- MCP server (stdio) that drives a locally running SolidWorks instance over the
  COM API, with all calls serialised on one dedicated STA worker thread.
- **Build**: `add_box`, `add_cylinder`, `add_cone`, `add_disc`,
  `add_extruded_profile`, `add_extruded_spline` (free-form), `add_revolved_profile`
  (general revolve), `add_swept_pipe` (round profile along a path),
  `add_swept_profile` (any cross-section along a path), `add_lofted_solid`.
- **Cut**: `add_hole`, `add_hole_on_face` (any planar face), `add_counterbore_hole`,
  `cut_profile`, `cut_profile_on_face`, `cut_slot`.
- **Modify**: `add_fillet`, `add_chamfer`, `add_shell`, `add_linear_pattern`,
  `add_circular_pattern`, `set_dimension`, `set_equation`, `set_material`, `rebuild`.
- **Inspect/measure**: `get_status`, `get_mass_properties`, `get_bounding_box`,
  `list_faces`, `list_edges`.
- **I/O**: `export` (STEP/STL/IGES/Parasolid/3MF, with STL/3MF tessellation
  resolution control), `screenshot`, `save_part`, `open_part`, `new_part`,
  `close_part`.
- Two-layer test suite (pytest): pure unit tests + SolidWorks integration tests
  that verify each feature's volume against a hand calculation.
- `scripts/m5_demo_bracket.py`: an end-to-end demo that builds a functional
  3D-print mounting bracket through the full build → measure → verify loop.

### Known limitations
- **Mirror** is not supported (both SolidWorks API routes fail on this build).
- Swept profiles require the path to start at the origin heading +X.
- 3D (non-planar) sweep paths, countersink holes, and embossed text are not yet
  implemented.
- Verified only against SOLIDWORKS 2026 (3DEXPERIENCE R2026x).
