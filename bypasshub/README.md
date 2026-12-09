This container manages the users for all the enabled services on the fly.

# ⌨️ CLI

To see all the available options, run this command:

```bash
docker compose exec bypasshub bypasshub --help
```

For example, you can run the following command to create a user. A random password is generated, so save it.

```bash
docker compose exec bypasshub bypasshub user add USERNAME
```

or, for removing a user:

```bash
docker compose exec bypasshub bypasshub user delete USERNAME
```

The created user has no time or traffic usage restrictions. You can limit the user's traffic usage to 1GB for one month with the following command. If either time or traffic is consumed, the user won't be able to connect to the services anymore.

```bash
docker compose exec bypasshub bypasshub plan \
  --start-date $(date +%s) \
  --duration $(( 30 * 24 * 3600 )) \
  --traffic $(( 10 ** 9 )) \
  USERNAME
```

# 🌩️ API

To manage the users with the RESTful API, enable the [`ENABLE_API`](../README.md#ENABLE_API) parameter and set the secret key with the [`API_KEY`](../README.md#API_KEY) parameter.

You can also enable the [`ENABLE_API_UI`](../README.md#ENABLE_API_UI) parameter to read the endpoints documentation and send requests directly from the browser at `https://$DOMAIN:$TLS_PORT/api?api-key=$API_KEY`. If you want to use something like `cURL` or send the requests programmatically, you can leave it disabled and provide the secret key with the `X-API-Key` header instead.

> **Note**  
> An HTTP 404 error is returned when authentication fails.

# 🔧 Configuration

Most of the `config.toml` parameters can be modified, but some are overridden by the global `.env` file.
