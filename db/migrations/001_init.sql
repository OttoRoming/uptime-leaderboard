create table if not exists status_checks (
    id text primary key,
    hostname text not null,
    success integer not null,
    reboot integer not null,
    uptime text,
    created_at text not null
);

