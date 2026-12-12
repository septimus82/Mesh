# Audio in Mesh

Mesh plays three kinds of sound, each on its own **bus**, and every bus is scaled by the **master** volume:

| Bus | What plays on it | Its volume |
|---|---|---|
| **Music** | a room's soundtrack; battle music | `music_volume` |
| **Ambience** | sounds in the world (a stream, birds in the trees) and the weather (rain, wind) | `ambience_volume` |
| **SFX** | one-shot sounds: footsteps, hits, interactions, UI | `sfx_volume` |

A sound's loudness is its own volume × its bus's volume × the master volume. Muting keeps the volumes, so unmuting restores them.

**When a change is heard:**
- **Music and ambience:** a volume change or a mute applies at once to the tracks and loops already playing, mid-crossfade included; nothing restarts.
- **Sound effects:** each one-shot takes its bus's level when it starts and keeps it. A change, or a mute, is heard from the next sound effect; any already sounding finish as they began (most last under a second).

**Where the volumes come from:**
- the project's `config.json` (`master_volume`, `music_volume`, `ambience_volume`, `sfx_volume`);
- the player's own settings: the Music, SFX and Ambience sliders in the pause menu's and the main menu's Settings, kept in `user_settings.json`;
- the console (`set volume`, `set music`, `set sfx`, `set ambience`).

## A room's music

A room's `settings` decide its music as it is entered: on walking in through a door, on loading a save, and on entering a room again.

In Mesh Studio: Audio > **Room music...** sets these for the room being edited: **Continue previous music** (no `music` setting), **Silence** (`null`) or **Play a track** (a project file; Import music file... copies one into `assets/music/`). Rooms > **Set as starting room** chooses the room a new game starts in (Milestone 23D).

| The room's settings | What plays |
|---|---|
| no `music` setting | **the music playing carries on**: a track from an earlier room, or silence |
| `"music": null` or `""` | **silence**: the music stops (or fades out) |
| `"music": "assets/music/theme.ogg"` | that track, at `music_volume` (0–1, default 1) |
| `"music"` set to the track already playing | it **carries on uninterrupted**: not restarted; only its volume eases to this room's |
| `"music"` set to a file that can't be played | the music playing carries on; the error is logged once, and the file isn't tried again until it changes |
| `"music"` set to anything else (a number, an object) | treated as no setting, with a warning |

Before Milestone 21A the scene loader gave every room `"music": null` when it had no music setting, so every room without music stopped it. Rooms written by Mesh's compact saving also lost an authored `"music": null` (it matched that default). Both are fixed.

**Loading a saved game:** a save records the music playing when it was made. A room with its own `music` setting plays that, as when it is entered. A room without one plays the music the save recorded. Saves made before Milestone 21A recorded no music: loading one into a room without a music setting keeps whatever is playing.

**Theme ambience:** a room with a `region_theme` and no music setting gets its theme's ambient track, when that file exists. None of the theme tracks (`forest_ambience.mp3`, `lava_rumble.mp3`, `void_hum.mp3`) ships yet, so these rooms keep the music playing.

## Crossfades

With `music_crossfade_enabled` on, in the project's `config.json` or a room's settings, a change of track is a crossfade:

- the new track starts at once while the old one fades out over `music_crossfade_out_s`;
- the new track fades in over `music_crossfade_in_s`;
- both play during the overlap;
- once the old track is silent, its player is stopped and released.

Off (the default), changes are immediate.

**Fading to silence:** with crossfade on, a room with `"music": null` fades the music out.

**Mid-crossfade changes:**
- **Going straight back** to a room whose track is still fading out fades that track back in from where it is; it doesn't restart.
- **Rapid room changes:** at most three tracks fade out at once; older ones are cut. Players can't pile up.

**Pausing:** fades continue while the game is paused (the music keeps playing under the pause menu).

## Sounds in the world (Milestone 21B)

A **sound emitter** is a sound heard from a place: a stream, birds in a tree, a humming machine. It plays louder as the player comes near and quieter as they leave, from their side in stereo. It works the same in 2D and HD-2D rooms.

**Placing one in Mesh Studio:**
1. Open the room.
2. Choose **Sound** in the top bar, then **+ Add sound**; or **Sound** in the Objects list.
3. Click the map where it's heard from. In an HD-2D room that's the floor under the mouse, at its height.
4. In its inspector: **Choose sound...**, from the project's sounds or Mesh's sound library. A library sound is copied into the project's `assets/ambience`, so the game and its export have it. **Import sound file...** brings in your own (checked first: Studio says plainly if this computer can't play it).
5. Set its volume, how far it's heard and at full strength (in metres; 1 m is a tile), stereo, loop, quieter behind walls, on/off and fades. In an HD-2D room, also its height.
6. Drag it to move it; delete, copy, undo and redo it like any object. Its Conditions (Show when) work as any object's: a sound they leave out of the room when it loads is silent.
7. Save. Press Play (F4) to hear it.

While editing it shows as a speaker with two rings: full strength inside the filled one, silent beyond the outer one. The game never shows it.

**How it's heard:**
- Between the two rings the volume fades smoothly: there's no sudden change at either edge.
- In an HD-2D room heights count: a bird 4 m up in a tree is further from the player at its foot.
- Out of reach, an emitter has no player at all: nothing is decoded, so a room can have many.
- At most 12 play at once (the loudest), and at most 3 copies of one sound.
- Leaving a room stops its emitters (fading); coming back starts them again.

**Settings** (`behaviour_config.SoundEmitter`):

| Setting | Meaning | Default |
|---|---|---|
| `sound` | the file (`.wav`, `.ogg`, `.mp3`) | none |
| `volume` | 0–1, at full strength | 0.8 |
| `radius` | px: full strength within it | 64 (2 m) |
| `distance` | px: heard up to it (more than `radius`) | 320 (10 m) |
| `stereo` | heard from its side | on |
| `loop` | plays round (off: once each time the player comes near) | on |
| `enabled` | on or off | on |
| `fade_in`, `fade_out` | seconds, when it starts and stops | 1, 1 |
| `occlusion` | quieter while a wall stands between it and the player (below) | off |

### Behind walls (Milestone 21C1)

Turn on **Quieter behind walls** in a sound's inspector and it is turned down while a wall stands between it and the player: a stream behind a cottage, a machine in the next room. Walk out from behind the wall and it comes back.

**What you hear:**
- Behind a wall it plays at about a third of the loudness its distance gives it (0.35), and less from its side (its pan narrows to 0.4 of what it was): it reaches you round the wall.
- It changes over about a second, both ways. It's the same sound throughout: never stopped, restarted or doubled.
- Distance still counts behind a wall: nearer is louder.
- **It is quieter, not muffled.** Mesh's audio has volume and pan and no filters, so the sound keeps its brightness. A truly muffled sound would need a filter or a second, pre-muffled recording; neither is part of this.

**What counts as a wall:**

| Room | A wall is | Not a wall |
|---|---|---|
| 2D | a wall tile (the tile map's collision layer) on the straight line from the player to the sound | solid objects (a crate, a person); the tile the sound itself is on; the tile the player is on |
| HD-2D | a structure's wall collider at least 1.5 m tall and 1 m long, on the line from the player's ears (1.2 m up) to the sound at its own height | fences, railings, furniture, lamp posts; floors, platforms and raised ground; sculpted hills; water; a roof (it has no collider, cut away or not); a wall the sound or the player stands inside |

In an HD-2D room heights count: a sound up on a plateau is heard over a wall below it, and a doorway's gap lets it through.

**One answer per sound:** a wall is between or it isn't. How thick the wall is, and how far round it the sound must travel, aren't measured.

**Off unless you turn it on.** Rooms made before this have no `occlusion` setting and sound exactly as they did. Turning it off again removes the setting from the file.

**For AI tools:** `set_sound_emitter(..., occlusion=true)`.

**Mesh's sound library** (`assets/ambience`): rain, wind, flowing water, birdsong, and a forest or meadow. These are 10 s mono WAV loops: they play on every computer, and they loop without a seam. The four recorded ones are cut from CC0 recordings (authors and sources in `assets/NOTICE.md`); the wind is synthesised by Mesh.

## Weather heard

A room's rain and wind have sounds. In Studio's **Sound** panel:
- **Rain:** Off, Light, Steady or Heavy. That's the room's rain itself: it falls in the game.
- **Wind:** Calm, Breeze, Strong or Gusty.
- **Rain sound** and **Wind sound**, and their volumes. Turning rain or wind on without a sound chooses Mesh's own and copies it in.

**How they're heard:**
- The rain is as loud as the rain actually falling: the same measure as the ripples on water.
- The wind is as loud as it blows where the player is, gusts included.
- Both ease in and out over a second or two: rain that stops fades, it doesn't cut off.
- A room entered with the same rain keeps the same loop playing.
- An indoor room (`weather_exposure`) has no rain, so none is heard, unless it asks to hear the weather outside (below).

In the file: `settings.weather_sounds` (`rain`, `wind`, `rain_volume`, `wind_volume`, `indoors`).

### Weather heard from indoors (Milestone 21C2)

Step out of a rainy village into a cottage: the rain stops falling on you, and you can still hear it outside.

**In Mesh Studio**, in the indoor room's **Sound** panel:
1. The panel shows **Outdoors (rain and snow fall): Off** for an indoor room. Its Rain and Wind are labelled **Rain outside** and **Wind outside**: no rain is drawn in an indoor room.
2. Set **Rain outside** and **Wind outside** to the weather outside this room, usually the same as the room its door leads to. Their sounds are chosen with them, as outdoors.
3. Turn on **Hear outside weather indoors**.
4. The line under it says what will be heard, or why nothing will: no rain or wind is set, or one has no sound chosen.

**What you hear:**
- The room's rain and wind at about a third of their outdoor loudness (0.35).
- Coming in from a room with the same rain sound, the rain carries on and sinks over a second or two; going out, it rises again. It is the same loop: never stopped, restarted or doubled.
- **Quieter, not muffled:** Mesh's audio has no filters, so the weather keeps its brightness.

**Where the weather comes from:** only the indoor room's own settings. Nothing is carried over from the room you came from: a room with no rain set has no rain outside it. So a save loaded straight into the room, or a game started in it, sounds the same as walking in.

**Off unless you turn it on.** An indoor room without the setting is as it was: no rain is heard in it. (Its wind, if it has one with a sound, is heard at full strength, as it was before this; with the setting on, the wind is quieter too.) In an outdoor room the setting does nothing. Turning it off removes it from the file.

**For AI tools:** `set_weather_sounds(indoors=true)` in a room whose `weather_exposure` is `"indoor"` (`set_weather_exposure`), with its rain (`set_rain`) and wind (`set_wind`) set to the weather outside.

**Changing weather during play:** Mesh's weather is set per room, so the weather heard changes with the room. Within a room, each rain or snow effect has an on/off switch on the particle layer (`set_enabled`), the one Studio's weather preview uses. The sound follows it. There are no scripted weather changes yet.

**Loudness together:** when the ambience playing would add up past about two full-strength sounds, every ambience sound is turned down together, smoothly. A stream beside rain beside wind never piles up.

## Mesh Studio

The editor is silent. A room's music, sounds and weather play in play-tests (F4), as they would in the game, and stop when the play-test does.

## For engine code

`window.audio` is the `AudioManager` (`engine/audio.py`).

**Music:**

| Call | What it does |
|---|---|
| `transition_music(path, fade_out_s=, fade_in_s=, volume=, loop=)` | crossfade (the scene loader's call) |
| `play_music(path, volume=, loop=)` | from the start, at once |
| `stop_music()` | stops all music at once |
| `snapshot_music()` / `restore_music(snapshot)` | battle music's hand-off |

**Ambience:**

| Call | What it does |
|---|---|
| `play_loop(key, path, volume=, fade_in_s=, pan=, loop=, pitch=)` | keeps one loop per key: asked again, it isn't duplicated. Asked every frame with the same path (a sound emitter), only its volume, pan and pitch change; one still fading out after `stop_loop` fades back in. `pitch`: playback rate, 1.0 as recorded (a finite number above 0, else ValueError) |
| `stop_loop(key, fade_out_s=)` | stops that loop |
| `loops()` | the loops playing |

**Sound effects:** `play_sound(path, volume)`, `play_sound_at(path, world_pos, ...)`, `play_world_sfx(...)`. Distance attenuation, stereo pan and occlusion are unchanged.

**Volumes:**

| Call | What it does |
|---|---|
| `set_master_volume`, `set_music_volume`, `set_ambience_volume`, `set_sfx_volume` | set a volume |
| `set_muted(muted, bus="master")`, `is_muted(bus)` | mute or unmute everything, or one bus |
| `bus_gain(bus)` | a bus's volume × master, 0 while muted |

**Lifecycle:**
- `update(dt)` advances fades. The game calls it every frame, paused or not.
- `shutdown()` releases every player. The game window calls it when closing.
- `diagnostics()` reports what is playing, what is fading, the players held, the players released and the files that failed.
- `scene_music` (default on): Studio's editor turns it off, so rooms leave the music, their sounds and their weather alone.

**Sounds in the world:** `engine/sound_emitters.py` holds the soundscape: `window.soundscape`, `reset` on each room, `update` every frame. The behaviour is `engine/behaviours/sound_emitter.py`. Whether a wall stands between a listener and a sound is `engine/sound_occlusion.py` (`blockers`, `blocked`): asked only for emitters in reach with `occlusion` on, when the listener or the emitter has moved 8 px or the room's walls changed, at most four emitters an update. Studio and AI tools edit through `project_ops`:
- `set_sound_emitter` and `sound_emitter_of`;
- `set_weather_sounds` and `weather_sounds_of`;
- `set_rain` and `rain_strength`.

## The playback backend and its limits

Playback is Arcade's `Sound` over pyglet's media player: DirectSound on Windows (XAudio2 if DirectSound fails), OpenAL or PulseAudio elsewhere. Mesh puts DirectSound just before XAudio2 in pyglet's driver order; an order set on purpose without both (a test's `silent`) is left alone, and `ARCADE_SOUND_BACKENDS` (for example `xaudio2,silent`) picks another order. A volume plays as loud under DirectSound as under XAudio2 (0.5 is -6 dB): Mesh corrects pyglet's DirectSound conversion, which made every volume under 1 quieter. Measured with Arcade 3.3.3 and pyglet 2.1.11:

**What works:**
- **Overlap:** two streamed tracks play at once, each with its own live volume, so crossfades really overlap.
- **Looping:** music and ambience loop without a gap: WAV everywhere, and MP3 and OGG on Windows. The sound driver's own thread reads the file round and round (`engine/audio_loop.py`), so a slow frame or a room load at the join isn't heard. MP3 and OGG elsewhere (FFmpeg, GStreamer) use pyglet's looping, which restarts the file from the main thread: a gap of a frame or so, and longer if the game stalls there.
- **Room loads:** sound plays on while a room loads. About 2 s is queued ahead of the speaker, and DirectSound's mixer never waits for Python, so loading that holds the game up for under 2 s at a time isn't heard. (XAudio2, pyglet's Windows default, calls into Python every 10 ms from its mixer, so it broke up through any load: measured about 15 glitches a second of loading.) A game can queue more by setting `pyglet.media.drivers.base.AbstractAudioPlayer.audio_buffer_length` after importing the engine.
- **Silence inside a file:** an MP3 usually holds about 40 ms of it (encoder padding), so it has that gap however it is looped. For a loop, use WAV (or OGG Vorbis, which adds none). A file under 0.05 s keeps pyglet's looping.

**Limits:**
- **One player per streamed source:** a streamed source can't be played twice at once. Mesh opens a new stream for each track it starts, and never crossfades a track into itself (the same track carries on instead).
- **Releasing players:** a player must be released with `arcade.stop_sound`, not only paused. A paused player stays registered with Arcade for the rest of the game. That was Mesh's music before Milestone 21A: every change of track left one behind.
- **No effects:** there is no reverb, filtering or mixing graph; volume and pan are what each player has. For a one-shot sound effect behind an obstruction, Mesh plays a separate `*_muffled` file when the game provides one. A sound emitter set to be quieter behind walls is only turned down and narrowed: a loop can't be swapped for a muffled copy without a second player and a restart.
- **No device check:** Mesh can't check that sound reaches a speaker. With no audio device, pyglet's silent driver plays nothing, and the game runs on.
- **Decoding depends on the platform.** WAV is decoded by pyglet itself, everywhere. MP3 and OGG need a decoder from the system:
  - **Windows:** Media Foundation. It decodes MP3; OGG Vorbis only with Microsoft's optional codec extension installed.
  - **Other systems:** FFmpeg's libraries or GStreamer.

  A file no decoder can read is logged once ("Can't play …"), and the music playing carries on. WAV is the format that plays everywhere; test an OGG or MP3 on the platforms a game ships to.
- **Turning a loop on or off:** about 2 s is read ahead. Music asked for again with `loop=False` in the last 2 s of a pass plays once more through; one asked for with `loop=True` there starts again after a short gap.
- **A stall longer than the queue:** if the game is held up for more than 2 s in one go, DirectSound runs out and replays old sound, and pyglet loses its place by a lap of the queue, so old sound can go on for up to 2 s more after the stall.
- **Changing the sound device** (headphones unplugged, Bluetooth) under DirectSound is untried: pyglet's XAudio2 driver recovers from it (`engine/audio_loop.py` follows), its DirectSound driver has no such handling.
- **Truncated files:** a damaged file whose header is intact still loads. It plays as much as there is, in whole samples, and a looping one loops on that part.
- **Pan:** a mono sound pans fully, the way Arcade pans it: a position on the listener's left-right axis. A stereo file may pan less, depending on the driver. Mesh's library is mono for this reason.
- **Starting a stream:** it costs a few milliseconds. The first sound of a game also starts the audio driver (about 25 ms once). So emitters coming into reach start at most two a frame.
