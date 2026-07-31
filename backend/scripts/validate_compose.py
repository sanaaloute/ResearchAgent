#!/usr/bin/env python3
"""Offline structural validation of the Docker Compose file.

This script needs no Docker daemon and no compose CLI — it parses
``docker-compose.yml`` with PyYAML and checks the structure that
``docker compose config`` would normally validate:

- every ``depends_on`` target is a declared service;
- every named volume used by a service is declared in top-level ``volumes:``;
- build contexts and dockerfiles referenced by services exist on disk;
- no duplicate ``container_name`` across services;
- every service has at least one of ``image`` / ``build``;
- ``ports`` entries are well-formed (short or long syntax).

Exit code is 0 when everything validates, 1 otherwise; every problem is
printed as a clear ``ERROR`` line.

Usage:
    python backend/scripts/validate_compose.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BASE_COMPOSE = PROJECT_ROOT / "docker-compose.yml"

_PORT = r"(?:\$\{[^}]*\}|\d+(?:-\d+)?)"
_PORT_SHORT_RE = re.compile(
    rf"^(?:[0-9a-zA-Z:.\[\]-]+:)?{_PORT}:{_PORT}(?:/(?:tcp|udp|sctp))?$"
    rf"|^{_PORT}(?:/(?:tcp|udp|sctp))?$"
)
_PROTOCOLS = {"tcp", "udp", "sctp"}


def _load(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: top level must be a mapping")
    return data


def _services(compose: dict[str, Any]) -> dict[str, Any]:
    services = compose.get("services") or {}
    if not isinstance(services, dict):
        raise ValueError("services: must be a mapping")
    return services


def _is_bind_mount(source: str) -> bool:
    """True when a volume source is a host path rather than a named volume."""
    return (
        source.startswith((".", "/", "~"))
        or re.match(r"^[A-Za-z]:[\\/]", source) is not None  # Windows path
    )


def _check_ports(service: str, ports: Any, errors: list[str]) -> None:
    if ports is None:
        return
    if not isinstance(ports, list):
        errors.append(f"service '{service}': ports must be a list")
        return
    for entry in ports:
        if isinstance(entry, int):
            continue  # container port only
        if isinstance(entry, str):
            if not _PORT_SHORT_RE.match(entry):
                errors.append(
                    f"service '{service}': malformed ports entry {entry!r}"
                )
            continue
        if isinstance(entry, dict):
            target = entry.get("target")
            if not isinstance(target, int):
                errors.append(
                    f"service '{service}': long-syntax ports entry missing "
                    f"integer 'target': {entry!r}"
                )
            protocol = entry.get("protocol")
            if protocol is not None and protocol not in _PROTOCOLS:
                errors.append(
                    f"service '{service}': invalid port protocol {protocol!r}"
                )
            continue
        errors.append(f"service '{service}': malformed ports entry {entry!r}")


def _check_volumes(
    service: str,
    volumes: Any,
    declared: set[str],
    errors: list[str],
) -> None:
    if volumes is None:
        return
    if not isinstance(volumes, list):
        errors.append(f"service '{service}': volumes must be a list")
        return
    for entry in volumes:
        if isinstance(entry, str):
            source = entry.split(":", 1)[0]
            if source and not _is_bind_mount(source) and source not in declared:
                errors.append(
                    f"service '{service}': named volume '{source}' is not "
                    f"declared in top-level 'volumes:'"
                )
        elif isinstance(entry, dict):
            if entry.get("type", "volume") != "volume":
                continue  # bind/tmpfs mounts need no declaration
            source = entry.get("source") or entry.get("src")
            if source and not _is_bind_mount(str(source)) and source not in declared:
                errors.append(
                    f"service '{service}': named volume '{source}' is not "
                    f"declared in top-level 'volumes:'"
                )
        else:
            errors.append(f"service '{service}': malformed volume entry {entry!r}")


def _check_depends_on(
    service: str,
    depends_on: Any,
    services: dict[str, Any],
    errors: list[str],
) -> None:
    if depends_on is None:
        return
    if isinstance(depends_on, list):
        targets = depends_on
    elif isinstance(depends_on, dict):
        targets = list(depends_on.keys())
    else:
        errors.append(f"service '{service}': depends_on must be a list or mapping")
        return
    for target in targets:
        if target not in services:
            errors.append(
                f"service '{service}': depends_on target '{target}' "
                f"is not a declared service"
            )


def _check_build(
    service: str,
    build: Any,
    base_dir: Path,
    errors: list[str],
) -> None:
    if isinstance(build, str):
        context, dockerfile = build, None
    elif isinstance(build, dict):
        context = build.get("context", ".")
        dockerfile = build.get("dockerfile")
    else:
        errors.append(f"service '{service}': build must be a string or mapping")
        return
    context_path = (base_dir / str(context)).resolve()
    if not context_path.is_dir():
        errors.append(f"service '{service}': build context '{context}' does not exist")
        return
    if dockerfile:
        dockerfile_path = (context_path / str(dockerfile)).resolve()
        if not dockerfile_path.is_file():
            errors.append(
                f"service '{service}': dockerfile '{dockerfile}' not found "
                f"under build context '{context}'"
            )
    elif not (context_path / "Dockerfile").is_file():
        errors.append(
            f"service '{service}': no Dockerfile in build context '{context}'"
        )


def validate_file(path: Path, errors: list[str]) -> dict[str, Any]:
    """Validate the compose file; returns the parsed document."""
    label = path.name
    local: list[str] = []
    try:
        compose = _load(path)
    except (ValueError, yaml.YAMLError, OSError) as exc:
        errors.append(f"{label}: cannot parse: {exc}")
        return {}
    try:
        services = _services(compose)
    except ValueError as exc:
        errors.append(f"{label}: {exc}")
        return compose
    if not services:
        errors.append(f"{label}: no services declared")
        return compose

    declared_volumes = set((compose.get("volumes") or {}).keys())
    container_names: dict[str, str] = {}

    for name, spec in services.items():
        if not isinstance(spec, dict):
            local.append(f"service '{name}' must be a mapping")
            continue

        if not spec.get("image") and not spec.get("build"):
            local.append(f"service '{name}': has neither 'image' nor 'build'")

        container_name = spec.get("container_name")
        if container_name:
            if container_name in container_names:
                local.append(
                    f"service '{name}': duplicate container_name "
                    f"'{container_name}' (also used by "
                    f"'{container_names[container_name]}')"
                )
            else:
                container_names[container_name] = name

        _check_depends_on(name, spec.get("depends_on"), services, local)
        _check_volumes(name, spec.get("volumes"), declared_volumes, local)
        _check_ports(name, spec.get("ports"), local)
        if "build" in spec:
            _check_build(name, spec["build"], path.parent, local)

    errors.extend(f"{label}: {e}" for e in local)
    return compose


def main() -> int:
    errors: list[str] = []
    validate_file(BASE_COMPOSE, errors)

    if errors:
        print("Compose validation FAILED:", file=sys.stderr)
        for error in errors:
            print(f"  ERROR: {error}", file=sys.stderr)
        return 1
    print(f"Compose validation OK: {BASE_COMPOSE.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
