# Working on Mesh

- Before building a feature, or saying Mesh can't do something, read [docs/capabilities.md](docs/capabilities.md):
  what the engine already does (water, rivers, waterfalls, wind, weather, fire, lights, post-processing, sound,
  behaviours, room edits), how to turn each on, and its limits.
- A new behaviour, `settings.hd2d` key or room edit needs its line there; tests/test_capabilities_catalogue.py fails
  without it.
- Where does X live, and where does a change start? [docs/architecture/subsystems.md](docs/architecture/subsystems.md):
  one section per subsystem (owner modules, entry points, allowed dependencies, known traps).
- The rules in [AGENT_RULES.md](AGENT_RULES.md) apply.
