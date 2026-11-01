"""Tool registration with consistent annotations, metadata and the read-only switch."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

type ToolKind = Literal["read", "write", "generic"]
type ToolFn = Callable[..., Any]

META_KEY = "moodle"


@dataclass(frozen=True, slots=True)
class ToolInfo:
    name: str
    title: str
    group: str
    kind: ToolKind
    functions: tuple[str, ...]
    destructive: bool = False


@dataclass(slots=True)
class Registrar:
    """Registers a group's tools on the server. Write tools are skipped in read-only mode."""

    mcp: MCPServer[Any]
    read_only: bool
    group: str = ""
    registered: list[ToolInfo] = field(default_factory=list)

    def for_group(self, group: str) -> "Registrar":
        return Registrar(self.mcp, self.read_only, group, self.registered)

    def read(self, *, title: str, functions: Sequence[str]) -> Callable[[ToolFn], ToolFn]:
        annotations = ToolAnnotations(read_only_hint=True, open_world_hint=False)
        return self._register("read", title, functions, annotations)

    def write(
        self, *, title: str, functions: Sequence[str], destructive: bool, idempotent: bool = False
    ) -> Callable[[ToolFn], ToolFn]:
        annotations = ToolAnnotations(
            read_only_hint=False,
            destructive_hint=destructive,
            idempotent_hint=idempotent,
            open_world_hint=False,
        )
        return self._register("write", title, functions, annotations, destructive=destructive)

    def generic(self, *, title: str, read_only_hint: bool) -> Callable[[ToolFn], ToolFn]:
        """Tools that are always registered and enforce the read-only switch themselves."""
        annotations = ToolAnnotations(
            read_only_hint=read_only_hint,
            destructive_hint=None if read_only_hint else True,
            open_world_hint=False,
        )
        return self._register("generic", title, (), annotations, destructive=not read_only_hint)

    def _register(
        self,
        kind: ToolKind,
        title: str,
        functions: Sequence[str],
        annotations: ToolAnnotations,
        *,
        destructive: bool = False,
    ) -> Callable[[ToolFn], ToolFn]:
        def decorator(fn: ToolFn) -> ToolFn:
            if kind == "write" and self.read_only:
                return fn
            info = ToolInfo(fn.__name__, title, self.group, kind, tuple(functions), destructive)
            self.mcp.add_tool(
                fn,
                name=info.name,
                title=title,
                annotations=annotations,
                meta={META_KEY: {"group": info.group, "kind": kind, "functions": list(info.functions)}},
                structured_output=True,
            )
            self.registered.append(info)
            return fn

        return decorator
