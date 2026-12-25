# Mesh

Mesh is an engine and an editor for making games, written in Python. You can build flat 2D games, and HD-2D games: 3D
rooms with pixel-art characters walking through them.

| 2D | HD-2D (preview) |
|---|---|
| ![A small village from above: a house, paths, a pond and trees](assets/templates/adventure.png) | ![A 3D village street with stairs, stalls, lamps and shadows, and a pixel-art hero](assets/templates/hd2d_rpg.png) |

*The first rooms of two of the starter projects.*

- **Mesh Studio** is the editor. You build rooms, place objects, write conversations, set lights, weather and sound, and
  play the room you are working on.
- **Common game parts are there already:** walking, talking, doors, quests, items, combat, menus and saves.
  [What Mesh can do](docs/capabilities.md) lists them, with their limits.
- **An AI assistant can work with you.** It can read your rooms and suggest changes. While Mesh Studio is open, nothing
  changes until you accept it.
- **A game can be exported** to a folder that runs without Mesh Studio. It still needs Python: Mesh makes no `.exe`.

## Status

- Mesh is under active development. The version is 0.6.0 and **there is no release yet**, so things can still change.
- HD-2D is a preview: it works and is tested, but parts of it are experimental.
- Windows is used and tested the most. The tests also run on Linux (Ubuntu). macOS is not tested.

## Licence

**No licence has been granted for Mesh yet.** You can read the code here, but beyond what GitHub's own terms allow,
there is no permission to use, copy or distribute Mesh, or games made with it. If you would like to, please ask first:
[open an issue](https://github.com/septimus82/Mesh/issues). The steps below show how Mesh is set up and run; they don't
change this.

A few files in this repository were made by others and keep their own licences: see [assets/NOTICE.md](assets/NOTICE.md).

## Quickstart (Windows)

1. **What you need:** [Git](https://git-scm.com/downloads), and [Python](https://www.python.org/downloads/) 3.13, 3.12 or
   3.11 with its `py` launcher. The automatic tests run on 3.11 and 3.13. The Windows launcher below picks 3.13 first.
2. **Install Mesh.** Open the **Command Prompt** (PowerShell may refuse the `activate` line) in the folder where you keep
   your projects:

   ```bat
   git clone --depth 1 https://github.com/septimus82/Mesh.git
   cd Mesh
   py -3.13 -m venv .venv
   .venv\Scripts\activate
   python -m pip install -e .
   cd ..
   ```

   `--depth 1` leaves out the project's long history: about 120 MB to download instead of 640 MB. With another Python,
   change `3.13`.
   Every new Command Prompt needs the `activate` line once before `mesh` works: `Mesh\.venv\Scripts\activate` from the
   folder you are in now.
3. **Make a game and play it:**

   ```bat
   mesh new my_game
   cd my_game
   mesh play
   ```

   Walk with WASD, press E next to the Guide to talk, and press Esc for the menu.
4. **Edit it:** close the game and open Mesh Studio, in the same folder:

   ```bat
   mesh edit
   ```

   Click an object to edit it, right-click for more actions. Press **F4** (or the Play button) to play the room, and F4
   again to stop. Save with Ctrl+S.
5. **Export it:**

   ```bat
   mesh export build
   cd dist\bundle
   python main.py
   ```

   `dist\bundle` is the whole game. To run it, a computer needs Python and three packages: `arcade`, `pillow` and
   `jsonschema`. Read [Licence](#licence) before you share it.

**Other starting points.** Go back to the folder that holds `my_game` first. `mesh new my_village --template hd2d_rpg`
makes the 3D village ([its guide](docs/hd2d_preview.md)), `--template adventure` the 2D village, and `--template blank` an
empty map. `mesh --help` lists the first commands, `mesh --help-all` all of them.

**Without a terminal:** double-click `Mesh Engine.bat` in the Mesh folder. It opens a window where you make or open a
game. It uses the Python you installed, not the `.venv` from step 2; if a package is missing there, it says which, and
what to type.

### On Linux

Only the installation differs; then go on with step 3 (and write `dist/bundle` in step 5). Python must be 3.11 or newer,
and Ubuntu may need `sudo apt install python3-venv` first.

```bash
git clone --depth 1 https://github.com/septimus82/Mesh.git
cd Mesh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
cd ..
```

The automatic tests install Mesh, make projects and run games on Ubuntu, on a virtual screen.

## Connect an AI assistant

This needs one more package. In the Mesh folder, with the `.venv` active:

```bat
python -m pip install -e ".[mcp]"
```

Then, in your game's folder, `mesh mcp install` adds Mesh to Claude Desktop, and `mesh mcp config` prints the settings
for other assistants that support MCP. What the assistant can do is in [docs/mcp_server.md](docs/mcp_server.md).

## If something goes wrong

Run `mesh doctor` in your game's folder: it checks the project and names what is wrong. To report a bug,
[open an issue](https://github.com/septimus82/Mesh/issues) with:

- what you did, what you expected, and what happened instead;
- everything `mesh doctor` printed. Its first line says which Mesh, Python and system you have;
- the log: the text in the window you started from. If you double-clicked `main.py`, that window closes when the game
  crashes, so start the game from a Command Prompt with `python main.py`, and the text stays. Without such a
  window, as with `Mesh Engine.bat`, the log is a file in `%APPDATA%\Mesh\logs` on Windows: `launcher.log`, `studio.log`,
  or `game-` and the name of the game's folder. The run before is kept as `.previous.log`.

Issues are public, and both can contain folder names, so read them through first.

## Documentation

| | |
|---|---|
| [docs/capabilities.md](docs/capabilities.md) | Everything Mesh can do, one line each, and how to turn it on |
| [docs/hd2d_preview.md](docs/hd2d_preview.md) | Working on an HD-2D game |
| [docs/behaviours.md](docs/behaviours.md) | Every behaviour you can give an object, with its settings |
| [docs/quests.md](docs/quests.md) | Quests and the quest log |
| [docs/mesh_scene_spec.md](docs/mesh_scene_spec.md) | The room file format |
| [docs/packaging.md](docs/packaging.md) | What an export contains, and where players' saves go |
| [docs/user_guide.md](docs/user_guide.md) | Playing the sample game in this repository |
| [docs/developer_guide.md](docs/developer_guide.md) | Working on Mesh itself |
| [docs/README.md](docs/README.md) | All documents, and which of them describe Mesh today |

## Contributing

There is no licence yet, so please open an issue and ask before you write code. Then:

- **Branch:** start from `redesign/visual-editor` and open your pull request against it. `main` is an old version.
- **Read first:** [AGENT_RULES.md](AGENT_RULES.md), the rules every change follows, and
  [docs/architecture/subsystems.md](docs/architecture/subsystems.md), which says where things live.
- **Test what you changed.** In the Mesh folder:

  ```bat
  python -m pip install -e ".[dev]"
  python -m pytest tests/test_project_scaffold_contract.py
  ```

- **The whole suite is long.** `python -m pytest` runs over 17,000 tests; our CI splits them over two or three machines
  that each need 10 to 20 minutes. You can leave that to CI, which runs them on Windows and Linux for each pull request.
- **What your PC skips:** plain `pytest` leaves out the slowest tests, and skips those that draw in a real window. CI runs
  these after a merge. [The developer guide](docs/developer_guide.md) says how to run them yourself.
