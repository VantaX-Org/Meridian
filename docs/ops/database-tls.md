---
author: NXT Jidoku
---

# TLS to the database

Meridian connects to its own Postgres over the private `meridian-net` network, in plain text by default. When the database runs elsewhere (a managed Postgres, a separate host) or a security policy asks for encryption inside the host, turn on TLS with four settings in `.env`. Every engine reads them through `db/tls.py`: the API (asyncpg and psycopg2), the workers, beat, the migrate job and the sign-in check in the API middleware. Leaving them unset changes nothing.

| Setting | Meaning |
|---|---|
| `MERIDIAN_DB_SSLMODE` | One of the libpq modes: `disable`, `allow`, `prefer`, `require`, `verify-ca`, `verify-full`. An unknown value stops the process at start, so a typo never means "no TLS". |
| `MERIDIAN_DB_SSLROOTCERT` | Path inside the containers to the PEM file of the certificate authority that signed the server certificate. Unset: the system trust store. |
| `MERIDIAN_DB_SSLCERT` | Path to a client certificate, when the server asks for one. |
| `MERIDIAN_DB_SSLKEY` | Path to that certificate's private key. |

What each mode does:

- `require`: the connection is encrypted; the server certificate is not checked. It stops a passive listener, not an impostor.
- `verify-ca`: encrypted, and the server certificate must chain to `MERIDIAN_DB_SSLROOTCERT`.
- `verify-full`: as `verify-ca`, and the host name in `DATABASE_URL` must be a name in the certificate. Use this one for a database outside the host; it is what ASVS 4.0.3 requirement 9.2.2 asks for.
- `allow` and `prefer` try TLS and fall back to plain text. They are there for compatibility only.

## Turning it on

1. Give the Postgres server a certificate whose name matches the host in the database URLs (`db` for the bundled service, or the managed database's host name), and set `ssl = on` with `ssl_cert_file` and `ssl_key_file` in its configuration. For a managed database, download its CA bundle instead.
2. Put the CA file (and any client certificate and key, readable by user 10001) in a directory on the host, for example `/opt/meridian/certs/db`, and mount it read-only into the api, worker, beat and migrate services with a compose override:

   ```yaml
   # docker-compose.db-tls.yml
   services:
     api:     {volumes: ["/opt/meridian/certs/db:/etc/meridian/db-tls:ro"]}
     worker:  {volumes: ["/opt/meridian/certs/db:/etc/meridian/db-tls:ro"]}
     beat:    {volumes: ["/opt/meridian/certs/db:/etc/meridian/db-tls:ro"]}
     migrate: {volumes: ["/opt/meridian/certs/db:/etc/meridian/db-tls:ro"]}
   ```

3. Set in `.env`:

   ```
   MERIDIAN_DB_SSLMODE=verify-full
   MERIDIAN_DB_SSLROOTCERT=/etc/meridian/db-tls/ca.pem
   ```

4. Restart the stack with the override file added to the `-f` list. A wrong CA or host name shows in the api log as a certificate verification error at start, and nothing connects.

To require TLS on the server side as well, change the `host` lines of `pg_hba.conf` to `hostssl` for the `meridian` and `meridian_app` roles.

## Not covered

The command-line scripts under `scripts/` build their own engines from a URL given on the command line; add `?sslmode=verify-full&sslrootcert=...` to that URL when running them against a TLS-only database. Connections to customer databases registered as sources (`api/services/external_db.py`) have their own settings per system.

`tests/test_db_tls.py` holds the mapping from each mode to the driver settings.
