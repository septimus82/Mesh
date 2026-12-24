# Playing the sample game

The Mesh repository contains a sample game: a gallery of small rooms that show what the engine does. This page is for
playing it. To make a game of your own, start with the [README](../README.md).

## Starting it

1. Install Mesh as the [README](../README.md) says, and go to the Mesh folder with the `.venv` active.
2. Run `python main.py`.
3. A Project Browser opens. Press Enter on **Use current repo**, then choose **Start Game**.

You start in the gallery's hub. Signs and people tell you what is where. Walk into a portal to visit a room.

## Controls

| Action | Key | Description |
| :--- | :--- | :--- |
| **Move** | `W`, `A`, `S`, `D` or the arrow keys | Walk around. |
| **Interact** | `E` | Talk, open doors, pick up items. |
| **Attack** | `SPACE` | Hit what is in front of you, in the rooms where your character can fight. |
| **Inventory** | `TAB` | Open or close the inventory. Choose an item with the arrow keys. |
| **Quest log** | `Q` | Open or close the quest log. |
| **Character** | `C` | Open or close the character page. |
| **Help** | `H` | Show the keys. |
| **Quick save, quick load** | `F5`, `F9` | Save now; go back to that save. |
| **Pause** | `ESC` | Open the menu: Resume, Settings, Save Game, Load Game, Quit. |
| **Debug HUD** | `F3` | Show or hide some information for developers. |

The developer console and debug mode are for making a game, not for playing one: they work in `mesh play` in your own
project. See [console.md](console.md) and [input.md](input.md).

## Quests

The quest log (`Q`) shows every quest and what to do next. Some start when you talk to someone, others as soon as the
game begins.

## Health

Where your character can be hurt, your health is in the top left corner. At zero, press `SPACE` to try the room again.

## Saving and loading

- `F5` saves at once and `F9` loads that save. The pause menu saves and loads as many saves as you like, and the title
  screen's **Continue** loads the newest.
- The files are in the `saves` folder, inside the Mesh folder. The quick save is `saves/quicksave.json`.

## If something goes wrong

What went wrong is in the terminal you started the game from. The README says
[how to report a bug and what to send](../README.md#if-something-goes-wrong).
