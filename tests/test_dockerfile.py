"""Статические проверки инфраструктуры: Dockerfile, .dockerignore, compose.

Docker в песочнице нет, поэтому сборка проверяется парсингом (FIX-2, FIX-9):

- каждый ``COPY`` пути из ``.dockerignore`` обязан идти с ``--from=<stage>``:
  иначе сборка на чистом контексте падает (``web/dist`` исключается из
  контекста, но runtime-стадия пыталась его копировать);
- runtime-стадия обязана брать бандл из стадии ``web``;
- ``HEALTHCHECK`` обязан читать порт из ``${PORT:-10000}`` через ``sh -c``;
- compose не должен монтировать bind-mount, который создаётся на хосте
  с владельцем root (контейнер работает от uid 10001).
"""

import fnmatch
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
DOCKERIGNORE = (PROJECT_ROOT / ".dockerignore").read_text(encoding="utf-8")
COMPOSE = (PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8")


def _dockerignore_patterns() -> list[str]:
    """Неприкосновенные паттерны .dockerignore (без комментариев и инверсий)."""
    patterns = []
    for line in DOCKERIGNORE.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and not line.startswith("!"):
            patterns.append(line)
    return patterns


def _is_ignored(path: str, patterns: list[str]) -> bool:
    """Путь совпадает с паттерном .dockerignore (точное совпадение или glob)."""
    return any(fnmatch.fnmatch(path, pattern) or path == pattern for pattern in patterns)


def _logical_lines(text: str) -> list[str]:
    """Склеивает инструкции с переносами через ``\\`` в одну строку."""
    result: list[str] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if result and result[-1].endswith("\\"):
            result[-1] = result[-1][:-1] + " " + stripped
        else:
            result.append(stripped)
    # у последней строки тоже мог остаться перенос — убираем
    return [line.rstrip("\\").strip() for line in result]


def _copy_instructions() -> list[str]:
    """Все инструкции COPY с их аргументами."""
    return [line for line in _logical_lines(DOCKERFILE) if line.upper().startswith("COPY")]


def test_no_copy_from_context_of_ignored_paths():
    """COPY из build-контекста не должен ссылаться на исключённые пути."""
    patterns = _dockerignore_patterns()
    violations = []
    for line in _copy_instructions():
        if "--from=" in line:
            continue  # копирование из стадии, контекст не нужен
        args = line.split()[1:]
        # последний аргумент — назначение внутри образа
        sources = args[:-1]
        for source in sources:
            if _is_ignored(source, patterns):
                violations.append(source)
    assert not violations, (
        f"COPY ссылается на пути, исключённые .dockerignore (сборка упадёт): {violations}. "
        "Нужен COPY --from=<stage>."
    )


def test_runtime_stage_copies_dist_from_web_stage():
    """runtime-стадия берёт web/dist из стадии web, а не из контекста."""
    stages = re.split(r"^FROM\s+\S+", DOCKERFILE, flags=re.MULTILINE)
    runtime = stages[-1] if len(stages) > 1 else DOCKERFILE
    assert "COPY --from=web /build/dist web/dist" in runtime, (
        "в runtime-стадии нет COPY --from=web /build/dist web/dist — "
        "docker build падает, т.к. web/dist исключён из контекста"
    )


def test_healthcheck_uses_port_env():
    """HEALTHCHECK должен читать порт из ${PORT:-10000} через sh -c."""
    healthcheck = next(
        (line for line in _logical_lines(DOCKERFILE) if line.startswith("HEALTHCHECK")), ""
    )
    assert healthcheck, "HEALTHCHECK не найден"
    assert re.search(r"CMD\s+\[?\"?sh", healthcheck), "HEALTHCHECK должен запускаться через sh -c"
    assert "${PORT:-10000}" in healthcheck, "порт HEALTHCHECK захардкожен вместо ${PORT:-10000}"


def test_dockerfile_references_valid_named_stage():
    """--from=<stage> может ссылаться только на объявленную стадию."""
    stage_names = re.findall(r"^FROM\s+\S+\s+AS\s+(\w+)", DOCKERFILE, flags=re.MULTILINE)
    for line in _copy_instructions():
        match = re.search(r"--from=(\w+)", line)
        if match:
            assert match.group(1) in stage_names, f"стадия {match.group(1)} не объявлена в Dockerfile"


def test_compose_uses_named_volume_not_bind_mount():
    """compose монтирует именованный volume, а не bind-mount /tmp (FIX-9).

    Bind-mount создаётся на хосте с владельцем root, контейнер работает
    от uid 10001 — ``ensure_layout()`` ловит ``PermissionError`` и сервис
    не стартует. Именованный volume docker создаёт с нужными правами.
    """
    assert "tg_jobs:/tmp/tg_generator" in COMPOSE, "нужен именованный volume tg_jobs"
    assert "/tmp/tg_generator:/tmp/tg_generator" not in COMPOSE, "bind-mount недопустим (права root)"
    assert re.search(r"^volumes:\s*$", COMPOSE, flags=re.MULTILINE), "секция volumes не объявлена"
