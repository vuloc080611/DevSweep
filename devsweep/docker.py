"""Safe Docker resource discovery and cleanup helpers with named-volume protection."""

import json
import re
import shutil
import subprocess
from collections.abc import Callable, Sequence

from devsweep.models import DockerCleanResult, DockerResource, DockerResourceType

_DOCKER_SIZE_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([kKmMgGtTpP]?i?[bB])")
_ANON_VOLUME_HEX_RE = re.compile(r"^[0-9a-f]{64}$")

_SIZE_MULTIPLIERS: dict[str, int] = {
    "b": 1,
    "kb": 1000,
    "mb": 1000**2,
    "gb": 1000**3,
    "tb": 1000**4,
    "pb": 1000**5,
    "kib": 1024,
    "mib": 1024**2,
    "gib": 1024**3,
    "tib": 1024**4,
    "pib": 1024**5,
}

SUPPORTED_DOCKER_TYPES: tuple[DockerResourceType, ...] = (
    DockerResourceType.IMAGE,
    DockerResourceType.CONTAINER,
    DockerResourceType.VOLUME,
    DockerResourceType.BUILD_CACHE,
)

_DOCKER_TYPE_ALIASES: dict[str, DockerResourceType] = {
    "image": DockerResourceType.IMAGE,
    "images": DockerResourceType.IMAGE,
    "container": DockerResourceType.CONTAINER,
    "containers": DockerResourceType.CONTAINER,
    "volume": DockerResourceType.VOLUME,
    "volumes": DockerResourceType.VOLUME,
    "build_cache": DockerResourceType.BUILD_CACHE,
    "build-cache": DockerResourceType.BUILD_CACHE,
    "buildcache": DockerResourceType.BUILD_CACHE,
    "cache": DockerResourceType.BUILD_CACHE,
}


def parse_docker_types(raw_types: Sequence[str] | None) -> set[DockerResourceType] | None:
    """Parse CLI `--type` values for Docker commands into a set of DockerResourceType."""
    if not raw_types:
        return None

    parsed: set[DockerResourceType] = set()
    invalid: list[str] = []

    for raw_item in raw_types:
        for token in raw_item.split(","):
            cleaned = token.strip()
            if not cleaned:
                continue
            matched = _DOCKER_TYPE_ALIASES.get(cleaned.lower())
            if matched is None:
                invalid.append(cleaned)
            else:
                parsed.add(matched)

    if invalid:
        supported = ", ".join(rt.value for rt in SUPPORTED_DOCKER_TYPES)
        raise ValueError(
            f"Unknown Docker resource type(s): {', '.join(invalid)}. Supported types: {supported}"
        )

    return parsed or None


def is_anonymous_volume(name: str, labels: object = None) -> bool:
    """Return True only if a Docker volume is anonymous (never a user/compose named volume)."""
    if isinstance(labels, dict):
        if "com.docker.volume.anonymous" in labels:
            return True
        if any(str(k).startswith("com.docker.compose.") for k in labels):
            return False
    elif isinstance(labels, str):
        if "com.docker.volume.anonymous" in labels:
            return True
        if "com.docker.compose." in labels:
            return False

    # Anonymous Docker volumes are assigned 64-character lowercase SHA-256 hex IDs.
    return bool(_ANON_VOLUME_HEX_RE.match(name.strip()))


def parse_docker_size(raw: str) -> int:
    """Parse a Docker CLI human-readable size string (e.g. '1.5GB', '12MB (virtual 100MB)')."""
    if not raw:
        return 0
    match = _DOCKER_SIZE_RE.match(raw.strip())
    if not match:
        return 0
    value = float(match.group(1))
    unit = match.group(2).lower()
    multiplier = _SIZE_MULTIPLIERS.get(unit, 1)
    return round(value * multiplier)


def is_docker_installed() -> bool:
    """Return True if the Docker CLI binary is present on PATH."""
    return shutil.which("docker") is not None


def _run_docker(
    args: Sequence[str],
    timeout: int = 15,
) -> subprocess.CompletedProcess[str]:
    """Run a Docker CLI subcommand safely without invoking a shell."""
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def check_docker_available(timeout: int = 5) -> tuple[bool, str | None]:
    """Check whether Docker CLI is installed and the Docker daemon responds."""
    if not is_docker_installed():
        return False, "Docker CLI is not installed or not available in PATH."

    try:
        completed = _run_docker(["info", "--format", "{{.ServerVersion}}"], timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "Timed out while contacting the Docker daemon."
    except OSError as exc:
        return False, f"Unable to execute Docker CLI: {exc}"

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        if detail:
            return False, f"Docker daemon is not running or unreachable: {detail}"
        return False, "Docker daemon is not running or unreachable."

    return True, None


def _parse_json_lines(stdout: str) -> list[dict[str, object]]:
    """Parse newline-delimited JSON objects emitted by Docker `--format {{json .}}`."""
    parsed: list[dict[str, object]] = []
    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            parsed.append(obj)
    return parsed


def _get_volume_sizes() -> dict[str, int]:
    """Fetch per-volume byte sizes from `docker system df -v` when supported."""
    try:
        completed = _run_docker(["system", "df", "-v", "--format", "{{json .}}"])
    except (subprocess.TimeoutExpired, OSError):
        return {}
    if completed.returncode != 0:
        return {}

    sizes: dict[str, int] = {}
    for entry in _parse_json_lines(completed.stdout):
        volumes = entry.get("Volumes")
        if isinstance(volumes, list):
            for vol in volumes:
                if isinstance(vol, dict):
                    name = str(vol.get("Name", "")).strip()
                    size_str = str(vol.get("Size", ""))
                    if name:
                        sizes[name] = parse_docker_size(size_str)
    return sizes


def list_dangling_images() -> list[DockerResource]:
    """Return unused dangling Docker images (`dangling=true`)."""
    completed = _run_docker(
        ["images", "-f", "dangling=true", "--no-trunc", "--format", "{{json .}}"]
    )
    if completed.returncode != 0:
        return []

    resources: list[DockerResource] = []
    for item in _parse_json_lines(completed.stdout):
        image_id = str(item.get("ID", "")).strip()
        if not image_id:
            continue
        short_id = image_id.replace("sha256:", "")[:12]
        repo = str(item.get("Repository", "<none>"))
        tag = str(item.get("Tag", "<none>"))
        created = str(item.get("CreatedSince", "dangling"))
        resources.append(
            DockerResource(
                resource_id=image_id,
                name=f"{repo}:{tag} ({short_id})",
                resource_type=DockerResourceType.IMAGE,
                size_bytes=parse_docker_size(str(item.get("Size", "0B"))),
                status=created,
            )
        )
    return resources


def list_stopped_containers() -> list[DockerResource]:
    """Return stopped Docker containers (exited or created, never running)."""
    completed = _run_docker(
        [
            "ps",
            "-a",
            "--size",
            "--no-trunc",
            "-f",
            "status=exited",
            "-f",
            "status=created",
            "--format",
            "{{json .}}",
        ]
    )
    if completed.returncode != 0:
        return []

    resources: list[DockerResource] = []
    for item in _parse_json_lines(completed.stdout):
        container_id = str(item.get("ID", "")).strip()
        if not container_id:
            continue
        name = str(item.get("Names", "")).strip() or container_id[:12]
        status = str(item.get("Status", "stopped")).strip()
        resources.append(
            DockerResource(
                resource_id=container_id,
                name=name,
                resource_type=DockerResourceType.CONTAINER,
                size_bytes=parse_docker_size(str(item.get("Size", "0B"))),
                status=status,
            )
        )
    return resources


def _list_unused_volumes_with_protected(
    *,
    include_named: bool = False,
) -> tuple[list[DockerResource], list[str]]:
    """Return (cleanable_volumes, protected_named_volume_names)."""
    completed = _run_docker(
        ["volume", "ls", "-f", "dangling=true", "--format", "{{json .}}"]
    )
    if completed.returncode != 0:
        return [], []

    volume_sizes = _get_volume_sizes()
    resources: list[DockerResource] = []
    protected_named: list[str] = []

    for item in _parse_json_lines(completed.stdout):
        vol_name = str(item.get("Name", "")).strip()
        if not vol_name:
            continue
        driver = str(item.get("Driver", "local")).strip()
        anonymous = is_anonymous_volume(vol_name, item.get("Labels"))
        is_named = not anonymous

        if is_named and not include_named:
            protected_named.append(vol_name)
            continue

        status = f"driver: {driver} [NAMED - DATA RISK]" if is_named else f"driver: {driver}"
        resources.append(
            DockerResource(
                resource_id=vol_name,
                name=vol_name,
                resource_type=DockerResourceType.VOLUME,
                size_bytes=volume_sizes.get(vol_name, 0),
                status=status,
                is_named_volume=is_named,
            )
        )
    return resources, protected_named


def list_unused_volumes(*, include_named: bool = False) -> list[DockerResource]:
    """Return unused Docker volumes (excludes named DB/data volumes by default)."""
    resources, _ = _list_unused_volumes_with_protected(include_named=include_named)
    return resources


def list_build_cache() -> list[DockerResource]:
    """Return reclaimable Docker build cache summary from `docker system df`."""
    completed = _run_docker(["system", "df", "--format", "{{json .}}"])
    if completed.returncode != 0:
        return []

    resources: list[DockerResource] = []
    for item in _parse_json_lines(completed.stdout):
        if str(item.get("Type", "")).strip().lower() != "build cache":
            continue
        reclaimable_raw = str(item.get("Reclaimable", "0B")).strip()
        reclaimable_bytes = parse_docker_size(reclaimable_raw)
        if reclaimable_bytes <= 0:
            continue
        total_count = str(item.get("TotalCount", "?"))
        resources.append(
            DockerResource(
                resource_id="build-cache",
                name=f"Docker Build Cache ({total_count} entries)",
                resource_type=DockerResourceType.BUILD_CACHE,
                size_bytes=reclaimable_bytes,
                status=f"reclaimable: {reclaimable_raw}",
            )
        )
    return resources


def scan_docker_resources_detailed(
    *,
    include_named_volumes: bool = False,
    resource_types: set[DockerResourceType] | None = None,
) -> tuple[list[DockerResource], list[str]]:
    """Scan cleanable Docker resources and return (resources, protected_named_volume_names)."""
    resources: list[DockerResource] = []
    protected_named: list[str] = []

    if resource_types is None or DockerResourceType.CONTAINER in resource_types:
        resources.extend(list_stopped_containers())
    if resource_types is None or DockerResourceType.IMAGE in resource_types:
        resources.extend(list_dangling_images())
    if resource_types is None or DockerResourceType.VOLUME in resource_types:
        vols, protected_named = _list_unused_volumes_with_protected(
            include_named=include_named_volumes
        )
        resources.extend(vols)
    if resource_types is None or DockerResourceType.BUILD_CACHE in resource_types:
        resources.extend(list_build_cache())

    resources.sort(key=lambda item: (-item.size_bytes, item.resource_type.value, item.name))
    return resources, protected_named


def scan_docker_resources(
    *,
    include_named_volumes: bool = False,
    resource_types: set[DockerResourceType] | None = None,
) -> list[DockerResource]:
    """Scan all cleanable unused Docker resources safely (protects named volumes by default)."""
    resources, _ = scan_docker_resources_detailed(
        include_named_volumes=include_named_volumes,
        resource_types=resource_types,
    )
    return resources


def _clean_command_for_resource(resource: DockerResource) -> list[str]:
    """Build a safe Docker removal command that never force-removes in-use images/containers."""
    if resource.resource_type == DockerResourceType.CONTAINER:
        return ["rm", resource.resource_id]
    if resource.resource_type == DockerResourceType.IMAGE:
        # Never pass `-f`: Docker refuses removal if any container still references this image.
        return ["image", "rm", resource.resource_id]
    if resource.resource_type == DockerResourceType.VOLUME:
        return ["volume", "rm", resource.resource_id]
    if resource.resource_type == DockerResourceType.BUILD_CACHE:
        return ["builder", "prune", "-f"]
    raise ValueError(f"Unsupported Docker resource type: {resource.resource_type}")


_CLEAN_PRIORITY: dict[DockerResourceType, int] = {
    DockerResourceType.CONTAINER: 0,
    DockerResourceType.IMAGE: 1,
    DockerResourceType.VOLUME: 2,
    DockerResourceType.BUILD_CACHE: 3,
}


def clean_docker_resources(
    resources: Sequence[DockerResource],
    dry_run: bool = False,
    on_progress: Callable[[DockerResource, int, int], None] | None = None,
) -> DockerCleanResult:
    """Safely remove selected unused Docker resources without touching active containers/images."""
    result = DockerCleanResult()
    # Remove stopped containers before images/volumes so released dependencies clean cleanly.
    ordered = sorted(resources, key=lambda item: _CLEAN_PRIORITY.get(item.resource_type, 99))
    total = len(ordered)

    for index, resource in enumerate(ordered, start=1):
        if on_progress is not None:
            on_progress(resource, index, total)

        if dry_run:
            result.skipped.append((resource.name, "Dry run - no Docker resources removed"))
            continue

        cmd = _clean_command_for_resource(resource)
        try:
            completed = _run_docker(cmd, timeout=60)
        except (subprocess.TimeoutExpired, OSError) as exc:
            result.failed.append((resource.name, str(exc)))
            continue

        if completed.returncode != 0:
            err_msg = (completed.stderr or completed.stdout).strip() or "Docker command failed"
            result.failed.append((resource.name, err_msg))
            continue

        result.cleaned.append(resource)
        result.reclaimed_bytes += resource.size_bytes

    return result
