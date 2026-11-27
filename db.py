import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from ipaddress import IPv4Address, IPv6Address
from pathlib import Path
from uuid import UUID, uuid4

from databases import Database

type IPAddress = IPv4Address | IPv6Address

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "sqlite+aiosqlite:///data/uptime-leaderboard.db"
)

database = Database(DATABASE_URL)

_MIGRATIONS_DIR = Path(__file__).parent / "db" / "migrations"


@dataclass
class StatusCheck:
    id: UUID
    hostname: str
    success: bool
    reboot: bool
    uptime: timedelta | None
    created_at: datetime


def _ensure_database_dir() -> None:
    if DATABASE_URL.startswith("sqlite"):
        path = DATABASE_URL.split(":///", 1)[1]
        Path(path).parent.mkdir(parents=True, exist_ok=True)


async def _apply_migrations() -> None:
    await database.execute(
        """
        create table if not exists applied_migrations (
            name text primary key,
            applied_at text not null
        )
        """
    )

    for path in sorted(_MIGRATIONS_DIR.glob("*.sql")):
        name = path.name
        applied = await database.fetch_val(
            "select 1 from applied_migrations where name = :name", {"name": name}
        )
        if applied:
            continue

        statements = "\n".join(
            line
            for line in path.read_text().splitlines()
            if line.strip() and not line.strip().startswith("--")
        )

        async with database.transaction():
            for statement in statements.split(";"):
                if statement.strip():
                    await database.execute(statement)
            await database.execute(
                """
                insert into applied_migrations (name, applied_at)
                values (:name, :applied_at)
                """,
                {"name": name, "applied_at": datetime.now().isoformat()},
            )


async def connect() -> None:
    _ensure_database_dir()
    await database.connect()
    await _apply_migrations()


async def disconnect() -> None:
    await database.disconnect()


@asynccontextmanager
async def transaction() -> AsyncGenerator[None]:
    async with database.transaction():
        yield


async def add_status_check(
    hostname: str, success: bool, reboot: bool, uptime: timedelta | None
) -> StatusCheck:
    status_check = StatusCheck(
        id=uuid4(),
        hostname=hostname,
        success=success,
        reboot=reboot,
        uptime=uptime,
        created_at=datetime.now(),
    )
    values = asdict(status_check)
    values["uptime"] = (
        str(values["uptime"].total_seconds()) if values["uptime"] is not None else None
    )
    await database.execute(
        """
        insert into status_checks (id, hostname, success, reboot, uptime, created_at)
        values (:id, :hostname, :success, :reboot, :uptime, :created_at)
        """,
        values,
    )
    return status_check


async def get_last_successful_status_check(hostname: str) -> StatusCheck | None:
    row = await database.fetch_one(
        """
        select id, hostname, success, reboot, uptime, created_at
        from status_checks
        where hostname = :hostname and success = true
        order by created_at desc
        limit 1
        """,
        {"hostname": hostname},
    )
    if row is None:
        return None

    return StatusCheck(
        id=UUID(row["id"]),
        hostname=row["hostname"],
        success=bool(row["success"]),
        reboot=bool(row["reboot"]),
        uptime=(
            timedelta(seconds=float(row["uptime"]))
            if row["uptime"] is not None
            else None
        ),
        created_at=datetime.fromisoformat(row["created_at"]),
    )


async def get_recent_status_checks() -> list[StatusCheck]:
    rows = await database.fetch_all(
        """
        select id, hostname, success, reboot, uptime, created_at
        from (
            select
                id, hostname, success, reboot, uptime, created_at,
                row_number() over (
                    partition by hostname order by created_at desc
                ) as rn
            from status_checks
        )
        where rn <= 60
        order by hostname, created_at desc
        """
    )
    return [
        StatusCheck(
            id=UUID(row["id"]),
            hostname=row["hostname"],
            success=bool(row["success"]),
            reboot=bool(row["reboot"]),
            uptime=(
                timedelta(seconds=float(row["uptime"]))
                if row["uptime"] is not None
                else None
            ),
            created_at=datetime.fromisoformat(row["created_at"]),
        )
        for row in rows
    ]
