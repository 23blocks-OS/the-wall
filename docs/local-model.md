# A local model (optional)

The wall can use a language model to sort mail from people (customer, opportunity, needs you, waiting), to write a
one-line summary of important mail, and to write a short morning digest. It works without a model too: then rules
sort the mail.

The model is a shared client (`[local_model]` in `wall.toml`), not a page. Any connector may use it. Today the
mail connector does.

## Privacy

The text of your mail goes to the model address that you configure, and nowhere else. Use a model that runs on
your own network. If you point the wall at a hosted service, your mail goes to that service: decide this with care.

The wall cleans each message before it goes to the model: no quoted replies, no signatures, no links, at most
about 1,500 characters. Message text is put in a fence, and the model's answer must be strict JSON with known values.
Messages that try to give orders to the model never go to the top of the wall.

## Ollama, the simplest way

1. Install Ollama on the wall machine, or on another machine on your network that has a GPU
   (see ollama.com for the install command).
2. Get a model. A small instruction model works well for sorting:

   ```sh
   ollama pull llama3.1:8b
   ```

3. Ollama gives an OpenAI-compatible address. In `local/wall.toml`:

   ```toml
   [local_model]
   url = "http://127.0.0.1:11434/v1/chat/completions"
   model = "llama3.1:8b"
   ```

   On another machine, use its address, for example `http://192.0.2.50:11434/v1/chat/completions`. By default,
   Ollama listens only on 127.0.0.1. To let the wall reach it from another machine, set `OLLAMA_HOST=0.0.0.0` for
   the Ollama service, and allow only the wall machine in your firewall.

4. Check it: `sudo bin/wall once mail`. The log line `model: ok N` means the model answered.

## Other servers

Any server with the OpenAI chat completions API works: llama.cpp server, LM Studio, vLLM, LocalAI, or a gateway in
front of them. If it needs a key, load the key as a secret and name it:

```toml
[local_model]
url = "http://192.0.2.50:8080/v1/chat/completions"
model = "my-model"
api_key_secret = "local_model.key"
```

```sh
sudo bin/wall secret set local_model.key
```

Never put the key in `url` or in `headers`: the wall refuses this.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `url` | `http://127.0.0.1:11434/v1/chat/completions` | The chat completions address |
| `model` | `llama3.1:8b` | The model name |
| `model_sort`, `model_summary`, `model_digest` | `model` | A different model for one job |
| `parallel` | 1 | Requests at the same time |
| `rate_per_min` | 60 | Requests per minute, at most |
| `timeout` | 90 | Seconds to wait for one answer |
| `json_mode` | true | Ask for JSON output (turn off if the server refuses `response_format`) |
| `headers` | {} | Extra headers (not for keys) |

## Tip: one model in GPU memory

A small GPU can keep only one model in memory. If `model_sort`, `model_summary` and `model_digest` name different
models, the server loads and unloads them all the time, and each answer is slow. Use one model for all three jobs,
and keep `parallel = 1` on a small GPU. If the model is down, the wall goes on with rules and tries again later.
