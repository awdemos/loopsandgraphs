# Optional Lean verification scaffold

Bundled with the skill; moved verbatim out of `SKILL.md`.
For environments that support it, the control graph and obligations can be checked by a small Lean 4 module. The module does not prove your code is correct; it proves the plan is internally consistent.

```lean4
import Std.Data.HashSet
import Std.Data.HashMap

structure UnitId where
  name : String

inductive NodeType
  | splitter | worker | code | gate | merge

structure UnitNode where
  id : UnitId
  nodeType : NodeType
  owner : String
  touches : List String
  dependsOn : List UnitId
  check? : Option (String -> Bool)
  reversible : Bool

structure ControlGraph where
  nodes : List UnitNode
  edges : List (UnitId × UnitId)

def touchesOverlap (u v : UnitNode) : Bool :=
  u.touches.any (fun x => v.touches.contains x)

def dependencyDisclosure (g : ControlGraph) : Bool :=
  g.nodes.all fun u =>
    g.nodes.all fun v =>
      if u.id.name ≠ v.id.name && touchesOverlap u v
      then u.dependsOn.contains v.id || v.dependsOn.contains u.id
      else true

def gateDecision (deterministic : Option Bool) (reversible : Bool) : String :=
  match deterministic, reversible with
  | some false, _ => "closed"
  | _, false => "human"
  | _, true => "open"

theorem deterministic_failure_implies_closed
    (d : Option Bool) (r : Bool)
    (h : d = some false) :
    gateDecision d r = "closed" := by
  simp [gateDecision, h]
```
