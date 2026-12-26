"""Asset loading and caching utilities for Mesh Engine."""

from __future__ import annotations

import hashlib
import inspect
import weakref
from pathlib import Path
from typing import Any, Dict, Optional, cast

import engine.optional_arcade as optional_arcade

from .logging_tools import get_logger
from .paths import resolve_path

logger = get_logger(__name__)


def _uses_arcade3_spritesheet_api() -> bool:
    """Arcade 3 returns a SpriteSheet from load_spritesheet(file_name) only."""
    load_fn = getattr(optional_arcade.arcade, "load_spritesheet", None)
    if not callable(load_fn):
        return False
    try:
        params = inspect.signature(load_fn).parameters
    except (TypeError, ValueError):
        return False
    if "sprite_width" in params or "columns" in params:
        return False
    return len(params) <= 1


class AssetManager:
    """Simple texture cache that avoids reloading the same file multiple times."""

    def __init__(self) -> None:
        self._textures: Dict[str, optional_arcade.arcade.Texture] = {}
        # Sliced sprite-sheet frames: every load of a room asks again for each animation's frames, and decoding and
        # slicing the sheet each time cost ~75 ms a Mesh Studio reload. Cleared with the textures (hot reload).
        self._sheets: Dict[tuple[str, int, int, int, int], list[optional_arcade.arcade.Texture]] = {}
        # Path -> (its whole texture as kept in _textures, the digest of the file its pixels were found equal to), so
        # each of a sheet's clips doesn't decode the file again (nothing is kept alive for this).
        self._sheet_files: Dict[str, tuple[weakref.ref[Any], bytes]] = {}
        self._placeholder: Optional[optional_arcade.arcade.Texture] = None

    def _resolve_path(self, path: str) -> str:
        return str(resolve_path(path))

    def _load_texture_internal(self, path: str) -> Optional[optional_arcade.arcade.Texture]:
        if not Path(path).is_file():
            logger.debug("Texture file not found: '%s'", path)
            return None
        try:
            texture = optional_arcade.arcade.load_texture(path)
            logger.debug("Loaded texture '%s'", path)
            return texture
        except Exception as exc:  # noqa: BLE001  # REASON: asset texture load backend isolation
            logger.error("Failed to load texture '%s': %s", path, exc)
            return None

    def get_texture(self, path: str) -> Optional[optional_arcade.arcade.Texture]:
        key = self._resolve_path(path)
        if key in self._textures:
            return self._textures[key]

        texture = self._load_texture_internal(key)
        if texture is None:
            texture = self._get_placeholder_texture()
        if texture is not None:
            self._textures[key] = texture
        return texture

    def get_texture_piece(self, path: str, rect: tuple[int, int, int, int]) -> Optional[optional_arcade.arcade.Texture]:
        """The piece ``rect`` (x, y, width, height, from the top left) of a picture, cut from the whole one kept here, so
        however many pieces are asked for, the file is read once. None if it can't be read; ValueError for a piece that
        isn't in the picture. The caller keeps the piece."""
        whole = self.get_texture(path)
        if whole is None or whole is self._placeholder:
            return None
        return whole.crop(*rect)

    def load_sprite_sheet(
        self,
        path: str,
        frame_width: int,
        frame_height: int,
        total_frames: int,
        start_frame: int = 0,
    ) -> list[optional_arcade.arcade.Texture]:
        """Load and slice a sprite sheet into a list of textures."""
        resolved_path = self._resolve_path(path)
        key = (resolved_path, int(frame_width), int(frame_height), int(total_frames), int(start_frame))
        if key in self._sheets:
            return list(self._sheets[key])
        textures = self._slice_sprite_sheet(path, resolved_path, frame_width, frame_height, total_frames, start_frame)
        if textures:
            self._sheets[key] = list(textures)
        return textures

    def _slice_sprite_sheet(self, path: str, resolved_path: str, frame_width: int, frame_height: int,
                            total_frames: int, start_frame: int) -> list[optional_arcade.arcade.Texture]:
        if not Path(resolved_path).is_file():
            logger.error("Failed to load sprite sheet '%s': file not found", path)
            return []

        # Load the full texture to get dimensions and calculate columns
        full_texture = self.get_texture(path)
        if not full_texture:
            return []

        img_width = full_texture.width
        columns = img_width // frame_width
        if columns <= 0:
            columns = 1

        try:
            # We need to load enough frames to reach start_frame + total_frames
            count_to_load = start_frame + total_frames

            if _uses_arcade3_spritesheet_api():
                sheet = self._open_sheet(resolved_path, full_texture)
                get_grid = getattr(sheet, "get_texture_grid", None)
                if not callable(get_grid):
                    raise TypeError("Arcade SpriteSheet missing get_texture_grid")
                if callable(getattr(sheet, "get_texture", None)):
                    # Only the clip's own frames: a frame costs its hash and hit box, and a clip late in a big sheet
                    # made (and dropped) every frame before it.
                    width, height = int(frame_width), int(frame_height)
                    wanted = range(int(count_to_load))
                    if start_frame > 0:
                        wanted = wanted[start_frame:]
                    return [sheet.get_texture(optional_arcade.arcade.LBWH(
                        i % int(columns) * width, i // int(columns) * height, width, height)) for i in wanted[:total_frames]]
                textures = cast(
                    list[optional_arcade.arcade.Texture],
                    get_grid(
                        size=(int(frame_width), int(frame_height)),
                        columns=int(columns),
                        count=int(count_to_load),
                        margin=(0, 0, 0, 0),
                    ),
                )
            else:
                raise TypeError("load_spritesheet isn't the one Arcade 3 has (without arcade, its stand-in cuts no sheets)")

            # Slice the specific range requested
            if start_frame > 0:
                if start_frame < len(textures):
                    textures = textures[start_frame:]
                else:
                    textures = []

            # Trim to requested count
            textures = textures[:total_frames]

            logger.debug("Loaded sprite sheet '%s' (subset %d frames)", path, len(textures))
            return textures
        except Exception as exc:
            logger.error("Failed to load sprite sheet '%s': %s", path, exc)
            return []

    def _open_sheet(self, resolved_path: str, full_texture: Any) -> Any:
        """The sheet as the file is now: read from the whole texture already in memory while that is what the file
        holds (its bytes compared each time, its pixels once), else decoded."""
        arcade = optional_arcade.arcade
        digest = hashlib.sha256(Path(resolved_path).read_bytes()).digest()
        known = self._sheet_files.get(resolved_path)
        if known is not None and known[0]() is full_texture and known[1] == digest:
            return arcade.SpriteSheet.from_image(full_texture.image)
        sheet = arcade.load_spritesheet(resolved_path)
        image, kept = getattr(sheet, "image", None), getattr(full_texture, "image", None)
        if (image is not None and kept is not None and (image.mode, image.size) == (kept.mode, kept.size)
                and image.tobytes() == kept.tobytes()):
            self._sheet_files[resolved_path] = (weakref.ref(full_texture), digest)
        return sheet

    def _get_placeholder_texture(self) -> Optional[optional_arcade.arcade.Texture]:
        if self._placeholder is not None:
            return self._placeholder

        placeholder_path = self._resolve_path("assets/placeholder.png")
        if Path(placeholder_path).is_file():
            texture = self._load_texture_internal(placeholder_path)
            if texture is not None:
                self._placeholder = texture
                logger.info("Using 'assets/placeholder.png' as fallback texture")
                return self._placeholder

        logger.info("Creating generated placeholder texture")
        color_module = optional_arcade.arcade.color
        neutral = getattr(color_module, "LIGHT_GRAY", getattr(color_module, "GRAY", (180, 180, 180, 255)))
        self._placeholder = optional_arcade.arcade.make_soft_square_texture(32, neutral, 255, 255)
        return self._placeholder

    def clear(self) -> None:
        self._textures.clear()
        self._sheets.clear()
        self._sheet_files.clear()

    def get_cache_size(self) -> int:
        """Return the number of cached textures."""
        return len(self._textures)
