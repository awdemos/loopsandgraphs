# Proof obligations: Loops and Graphs

Bundled with the skill. The `Why` and `Proof obligation` text for each of the 13 rules, moved verbatim out of `SKILL.md` to keep the auto-loaded controller thin. Load this file before emitting a plan artifact. The rule headlines and imperatives live in `SKILL.md`.

For every rule, **Why** explains the failure mode it prevents. **Proof obligation** states the invariant the stage output must satisfy. Obligations are on the control graph and artifact contracts, not on full program semantics, because project semantics are usually unavailable to Lean.

### 1. Write the check first

Why: Without an objective fail condition the node has no exit criterion and cannot distinguish progress from luck.

Proof obligation: Emit `check : Output -> {pass, fail}` such that:
- `Decidable (check o)` for every produced output `o`.
- `planned_scope` is a superset of the actual files/commands the unit will touch.

### 2. Split by blast radius

Why: A single owner and explicit scope localize failures and prevent one unit from silently depending on another's side effects.

Proof obligation: For every unit `u`, declare:
- `touches(u)`: the set of files, environment variables, and external resources it reads or writes.
- `depends_on(u, v)`: the set of units whose outputs it consumes.

Prove: `∀ u_i u_j . touches(u_i) ∩ touches(u_j) ≠ ∅ → depends_on(u_i, u_j) ∨ depends_on(u_j, u_i)`.

### 3. Draw the graph

Why: Edges encode real dependencies. Fake dependencies turn parallel work into a long queue.

Proof obligation: The directed graph `G = (Nodes, { (v,u) | depends_on(u, v) })` must be acyclic. Provide a topological order.

### 4. Run independent units in parallel

Why: Parallelism reduces wall-clock time only when units cannot corrupt each other's state.

Proof obligation: If units `u_i` and `u_j` are scheduled concurrently, prove there is no path between them in `G` and `touches(u_i) ∩ touches(u_j) = ∅`, or that the shared touch is read-only.

### 5. Loop inside every node

Why: Iteration with a termination measure prevents infinite rework; a stall means the current approach has insufficient information.

Proof obligation: For node `n`, define a well-founded measure `m_n : State -> Nat` that strictly decreases on every correction step, unless the same check failure repeats. Emit the sequence `(state, check_result, m_n)` for each loop iteration. Stall is detected when `check_result` repeats while `m_n` does not decrease.

### 6. Verify independently

Why: The implementer cannot be the sole judge of its own output.

Proof obligation: Declare verifier `V` and worker `W` with `context(V) ∩ write_context(W) = ∅`. The verifier emits `verify : Artifacts -> {pass, fail}` and evidence. The worker must not modify artifacts after verification begins.

### 7. Use four node types only

Why: Uniform node semantics make the graph predictable and the gate rules applicable everywhere.

Proof obligation: For every node `n`, `type(n) ∈ {splitter, worker, code, gate}`. A code node must additionally declare its transformation function `f` and a postcondition `post(f(input), output)`.

### 8. Return the unit, not the batch

Why: Returning a whole batch for one failure hides the root cause and expands rework.

Proof obligation: On failure, emit exactly one `FailureRecord` and prove `scope(failed_unit) ⊆ original_scope(failed_unit)`. All other units remain in their previous accepted or pending state.

### 9. Build two return paths

Why: Failures need correction; accepted facts need to shape future splits, not be re-derived.

Proof obligation: Define `return_edge(r)` with `kind(r) ∈ {failure, constraint}`. For a constraint edge, emit `Constraint(c, evidence, scope)`; for a failure edge, emit `FailureRecord` from rule 8.

### 10. Persist learning

Why: Without durable constraints, the same bad split can recur in the same project.

Proof obligation: Let `C` be the ordered list of constraints read at split time. After acceptance, produce `C' = C ++ [ (constraint, evidence, scope) ]`. Prove `C` is a prefix of `C'`. If storage is missing, annotate `session_only`.

### 11. Gate on evidence and reversibility

Why: Evidence ordering prevents a confident guess from overriding a failing test or a history of rollbacks.

Proof obligation: Define `gate_decision(e_det, e_traj, e_hist, e_model, reversibility) -> {open, closed, human}`. Prove that if `e_det = fail`, the decision is `closed`; if `reversibility = hard_to_reverse`, the decision is `human`; if `e_hist` is absent, it is marked `unknown`.

### 12. Put the human on the merge

Why: Intermediate approvals slow work and train the human to click yes; merge approval protects the irreversible moment.

Proof obligation: For every merge node `m`, declare `consequence(m)` and `reversibility(m)`. Prove `requires_human(m) ↔ (m is merge ∧ reversibility(m) ∈ {low, none})`.

### 13. Start small

Why: A small graph limits the blast radius of a misunderstood task before the learning loop has accumulated constraints.

Proof obligation: For the first execution of a task type, prove `|lanes| ≤ 3`, `|gates| = 1`, `|merges| = 1`, and the gate node precedes every worker node in the topological order.

