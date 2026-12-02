# Working on Mesh

- Before building a feature, or saying Mesh can't do something, read [docs/capabilities.md](docs/capabilities.md):
  what the engine already does (water, rivers, waterfalls, wind, weather, fire, lights, post-processing, sound,
  behaviours, room edits), how to turn each on, and its limits.
- A new behaviour, `settings.hd2d` key or room edit needs its line there; tests/test_capabilities_catalogue.py fails
  without it.
- The rules in [AGENT_RULES.md](AGENT_RULES.md) apply.
