# Advanced configuration

This guide describes advanced configuration methods.

## Environment variables and `.env` files

Some {term}`CLI` options, such as `--layout`, can be configured via environment variables.
This will be indicated in the usage message when running `nipoppy <SUBCOMMAND> --help`.

It is also possible to set these options using `.env` environment files.
Nipoppy searches the following locations (in order of decreasing priority):

1. {{dpath_root}}`/.env`: study-level
1. `~/.nipoppy/.env`: user-level

The overall order for determining the value of options is as follows (highest to lowest priority):

1. Command-line options that are explicitly passed when calling the command
1. Environment variables that are already defined at runtime
1. Environment variables loaded from `.env` file(s) (see above)
1. CLI default values

(default-config-override)=

## Overriding the global configuration file

The default configuration file created by `nipoppy init` can be overridden by creating a user-level configuration file at {{fpath_user_config}}. This can enable the setting of certain machine- or user-specific fields, such as the container command. It can also allow the pre-definition of variables for common pipelines.

The `--default-config` CLI flag can be used to ignore the user-level file and force the use of the original default global configuration file.

## Telemetry

Nipoppy can collect anonymous usage statistics (command name, return code/status, Nipoppy version, and country code) to help guide development.

You can control telemetry using the `--telemetry` / `--no-telemetry` CLI flags or the `NIPOPPY_TELEMETRY_ENABLED` environment variable (in your shell, {{dpath_root}}`/.env`, or `~/.nipoppy/.env`), following the standard priority order above:

- Accepted boolean values for `NIPOPPY_TELEMETRY_ENABLED` are Click's standard booleans (`1`/`0`, `true`/`false`, `t`/`f`, `yes`/`no`, `y`/`n`, `on`/`off`, case-insensitive). An empty value (`""`) is treated as unset, whitespace-only values parse as `False`, and any other value raises a CLI usage error.
- When no preference is configured on an interactive terminal, dataset commands prompt for confirmation (defaulting to **No** on Enter) and save your answer to {{dpath_root}}`/.env` (except under `--dry-run` or on read-only study directories). Non-interactive terminals skip the prompt without blocking, and non-dataset commands (`pipeline search`, `pipeline create`, `pipeline validate`, `pipeline upload`) do not prompt.
- Nipoppy does not create `~/.nipoppy/.env` automatically; to apply a preference globally across all studies, add `NIPOPPY_TELEMETRY_ENABLED=1` (or `0`) to `~/.nipoppy/.env`.
