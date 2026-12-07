from __future__ import annotations

from typing import Any

import engine.optional_arcade as optional_arcade
from engine.paths import resolve_path
from engine.render_queue import BatchKey, DrawSpriteCmd, RenderQueueStats, SpriteDrawList
from engine.swallowed_exceptions import _log_swallow


class ArcadeSpriteBatcher:
    def __init__(self, window: Any) -> None:
        self.window = window
        self.available = optional_arcade.arcade is not None
        # Per batch key, one persistent SpriteList for each time the key occurs in a single draw() (only neighbours
        # merge, so a key can make several batches). Lists and their sprites are updated in place every frame:
        # SpriteList.clear() rebuilds every GPU buffer of the list, which cost ~10 new buffers per batch per frame.
        # A list's capacity never shrinks (arcade only grows its buffers), so GPU memory is bounded by the number of
        # lists (the last frame's, plus its spares) times the most sprites each has held.
        self._sprite_lists: dict[BatchKey, list[Any]] = {}
        # A list isn't tied to a texture (arcade draws through its texture atlas), so a key needing a new list (an
        # animation's next frame) first takes a spare: a list begin_frame took from a key the last frame didn't draw
        # (spares no key took by the next begin_frame are freed then), else one from a key the last frame drew and
        # this one hasn't yet (when every sprite steps at once, the old keys are still kept this frame).
        self._spare_lists: list[Any] = []
        self._idle_keys: list[BatchKey] = []  # keys kept by begin_frame, to take lists from while undrawn
        # Sprites a key's lists shed this frame, reused before making new ones; emptied every begin_frame.
        self._sprite_pool: dict[BatchKey, list[Any]] = {}
        self._texture_cache: dict[Any, Any] = {}
        self._keys_used: dict[BatchKey, int] = {}  # key -> most lists one draw() used since begin_frame
        self._additive_warned = False

    def draw(self, draw_list: SpriteDrawList) -> RenderQueueStats:
        stats = RenderQueueStats()
        if not self.available or optional_arcade.arcade is None:
            return stats

        batches = draw_list.build_batches()
        stats.sprites_submitted = len(draw_list.commands)
        stats.batches_drawn = len(batches)
        stats.draw_calls_estimate = stats.batches_drawn
        stats.sprites_drawn = sum(len(cmds) for _, cmds in batches)

        current_blend = "normal"
        occurrences: dict[BatchKey, int] = {}
        for key, cmds in batches:
            if not cmds:
                continue
            blend = key.blend_mode
            if blend != current_blend:
                if blend == "additive":
                    self._enable_additive_blend()
                else:
                    self._restore_default_blend()
                current_blend = blend

            nth = occurrences.get(key, 0)
            occurrences[key] = nth + 1
            if nth >= self._keys_used.get(key, 0):
                self._keys_used[key] = nth + 1
            lists = self._sprite_lists.setdefault(key, [])
            if nth == len(lists):
                lists.append(self._take_list())
            sprite_list = lists[nth]
            self._fill(key, sprite_list, cmds)
            sprite_list.draw()

        if current_blend != "normal":
            self._restore_default_blend()
        return stats

    def begin_frame(self) -> None:
        """Forget the lists and pooled sprites of batch keys the last frame didn't draw.

        Keys are per texture (often ``id(texture)``), so keeping them all would grow with every texture the session
        ever drew, across rooms, and the pooled sprites would keep those textures alive. A frame draws through several
        flushes (scene, then each particle system), so pruning happens here, once per frame, not after each draw.
        Their lists become this frame's spares; the last frame's spares that no key took are freed. The pool is
        emptied: lists keep their own sprites across frames, and a list taken from another key sheds that key's
        sprites (and textures) into the taker's pool, which would otherwise grow for as long as the taker is drawn.
        """
        if self._spare_lists:
            self._release(self._spare_lists)
            self._spare_lists = []
            self._delete_released_gl_objects()
        for key in self._sprite_lists.keys() - self._keys_used.keys():
            self._spare_lists.extend(self._sprite_lists.pop(key))
        for key, used in self._keys_used.items():
            lists = self._sprite_lists[key]
            if len(lists) > used:  # lists only an earlier frame needed
                self._spare_lists.extend(lists[used:])
                del lists[used:]
        self._sprite_pool.clear()
        self._keys_used.clear()
        self._idle_keys = list(self._sprite_lists)

    def _take_list(self) -> Any:
        """A list for a key that has none to spare: a spare, else one from a key not drawn yet this frame (if that key
        is drawn later after all, it takes another the same way), else a new one."""
        if self._spare_lists:
            return self._spare_lists.pop()
        while self._idle_keys:
            key = self._idle_keys[-1]
            lists = self._sprite_lists.get(key)
            if not lists or key in self._keys_used:
                self._idle_keys.pop()
                continue
            sprite_list = lists.pop()
            if not lists:
                del self._sprite_lists[key]
            return sprite_list
        return optional_arcade.arcade.SpriteList()

    def _fill(self, key: BatchKey, sprite_list: Any, cmds: list[DrawSpriteCmd]) -> None:
        """Make ``sprite_list`` hold exactly one sprite per command, in order, updating the sprites it already has.

        pop() and append() keep the list's GPU buffers (append grows them only past their capacity), and arcade's
        setters skip unchanged values, so a frame like the last one writes little and creates nothing.
        """
        while len(sprite_list) > len(cmds):
            self._sprite_pool.setdefault(key, []).append(sprite_list.pop())
        for i, cmd in enumerate(cmds):
            texture = cmd.texture or self._resolve_texture(cmd)
            if i < len(sprite_list):
                sprite = sprite_list[i]
                self._set_texture(sprite, texture)
                self._apply_cmd(sprite, cmd)
            else:
                sprite = self._acquire_sprite(key, texture)
                self._apply_cmd(sprite, cmd)  # (before append: append writes all of the sprite's data once)
                sprite_list.append(sprite)

    @staticmethod
    def _release(sprite_lists: list[Any]) -> None:
        """Empty lists that are being dropped. Sprites and their lists reference each other, so a dropped list still
        holding sprites would keep its GPU buffers until Python's cycle collector ran; emptied, it is freed as soon as
        the caller lets go of it. (pop(), not clear(): clear() would build new buffers first.)"""
        for sprite_list in sprite_lists:
            while len(sprite_list):
                sprite_list.pop()

    def _delete_released_gl_objects(self) -> None:
        """Delete the GL objects of the lists just dropped now, not over the next frames. A drawn list's vertex array
        holds its buffers, and arcade's ctx.gc() lets go of the last object it deletes only as it returns: when that is
        a vertex array, one pass leaves its buffers queued until a later ctx.gc(), so the live GL object count could
        differ between frames that draw the same. ctx.gc() returns how many objects it deleted, so passes repeat until
        one deletes nothing. (ctx.gc() deletes only objects nothing references any more.)"""
        collect = getattr(getattr(self.window, "ctx", None), "gc", None)
        if callable(collect):
            while isinstance(deleted := collect(), int) and deleted:  # (a stand-in context's gc() may return a mock)
                pass

    def _apply_cmd(self, sprite: Any, cmd: DrawSpriteCmd) -> None:
        sprite.center_x = float(cmd.x)
        sprite.center_y = float(cmd.y)
        sprite.scale = float(cmd.scale)
        sprite.alpha = int(max(0, min(255, float(cmd.alpha))))
        sprite.angle = float(cmd.rotation)
        if cmd.color is None:  # untinted, as a new Sprite is: a kept or reused sprite may carry an earlier tint
            sprite.rgb = (255, 255, 255)
        else:
            try:
                sprite.color = cmd.color
            except Exception:
                _log_swallow("REND-001", "engine/render_queue_arcade.py pass-only blanket swallow")
                pass

    def _acquire_sprite(self, key: BatchKey, texture: Any) -> Any:
        pool = self._sprite_pool.get(key)
        if pool:
            sprite = pool.pop()
            self._set_texture(sprite, texture)
            return sprite
        sprite = optional_arcade.arcade.Sprite(texture)
        # Its own list of textures would hold its first texture for good, and lists (sprites and all) pass between
        # keys: the batcher only ever sets .texture, which that list (set_texture(n), lazy SpriteLists) isn't for.
        sprite.textures = []
        return sprite

    @staticmethod
    def _set_texture(sprite: Any, texture: Any) -> None:
        try:
            sprite.texture = texture
        except Exception:
            _log_swallow("REND-002", "engine/render_queue_arcade.py pass-only blanket swallow")
            pass

    def _resolve_texture(self, cmd: DrawSpriteCmd) -> Any:
        key = cmd.texture_key
        cached = self._texture_cache.get(key)
        if cached is not None:
            return cached

        texture = None
        if isinstance(key, tuple) and key:
            if key[0] == "sprite" and len(key) >= 2:
                path = str(key[1])
                rect = key[2] if len(key) > 2 else None
                try:
                    resolved = str(resolve_path(path))
                    if rect is not None:
                        x, y, w, h = rect
                        texture = optional_arcade.arcade.load_texture(resolved, x, y, w, h)
                    else:
                        manager = getattr(self.window, "assets", None)
                        if manager is not None:
                            texture = manager.get_texture(path)
                        else:
                            texture = optional_arcade.arcade.load_texture(resolved)
                except Exception:
                    texture = None
            elif key[0] == "shape" and len(key) >= 3:
                size = int(key[2])
                color = key[3] if len(key) > 3 else optional_arcade.arcade.color.WHITE
                texture = optional_arcade.arcade.make_circle_texture(size, color)

        if texture is None:
            texture = optional_arcade.arcade.make_circle_texture(4, optional_arcade.arcade.color.WHITE)

        self._texture_cache[key] = texture
        return texture

    def _enable_additive_blend(self) -> None:
        if optional_arcade.arcade is None:
            return
        gl = getattr(optional_arcade.arcade, "gl", None)
        ctx = getattr(self.window, "ctx", None)
        if gl is None or ctx is None or not hasattr(ctx, "blend_func"):
            self._log_additive_unavailable_once()
            return
        try:
            ctx.enable(ctx.BLEND)
        except Exception:
            _log_swallow("REND-003", "engine/render_queue_arcade.py pass-only blanket swallow")
            pass
        try:
            ctx.blend_func = gl.BLEND_ADDITIVE
        except Exception:
            self._log_additive_unavailable_once()

    def _restore_default_blend(self) -> None:
        if optional_arcade.arcade is None:
            return
        gl = getattr(optional_arcade.arcade, "gl", None)
        ctx = getattr(self.window, "ctx", None)
        if gl is None or ctx is None or not hasattr(ctx, "blend_func"):
            return
        try:
            ctx.blend_func = gl.BLEND_DEFAULT
        except Exception:
            return

    def _log_additive_unavailable_once(self) -> None:
        if self._additive_warned:
            return
        self._additive_warned = True
        print("[Mesh][RenderQueue] WARNING: additive blend unavailable; drawing as normal blend")

    def clear_texture_cache(self) -> int:
        count = len(self._texture_cache)
        self._texture_cache.clear()
        return count

    def clear_sprite_cache(self) -> int:
        pool_count = sum(len(pool) for pool in self._sprite_pool.values()) if self._sprite_pool else 0
        list_count = sum(len(lists) for lists in self._sprite_lists.values()) + len(self._spare_lists)
        for lists in (*self._sprite_lists.values(), self._spare_lists):
            try:
                self._release(lists)
            except Exception:
                _log_swallow("REND-004", "engine/render_queue_arcade.py pass-only blanket swallow")
                pass
        self._sprite_pool.clear()
        self._sprite_lists.clear()
        self._spare_lists.clear()
        self._idle_keys.clear()
        self._keys_used.clear()
        if list_count:
            self._delete_released_gl_objects()
        return pool_count + list_count
