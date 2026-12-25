# Envoy: assisted mapping, set-up and installation guide

Envoy helps analysts build integrations faster. It can:

- **Draft a mapping** from a source and a target sample, or a target from the format directory. Each target field gets a rule with a confidence and the reason.
- **Write a rule from plain words.** For example, "convert INR paise to rupees, round to 2 decimals" becomes `calc: "round({AmountPaise} / 100, 2)"`, with a preview on a sample.
- **Suggest sources for gaps.** In a gap analysis, a mandatory field with no source gets a suggestion, e.g. "Missing DebtorAccount; suggested source AcctNo; confidence 92%".

Envoy suggests and a person decides. Nothing is applied until someone ticks a suggestion, and the resulting integration still goes through maker-checker approval like any other change.

---

## 1. Who can switch it on and use it

| What | Who |
|---|---|
| Switch Envoy on or off, choose the engine, connect a model | Administrators only (the `roles.manage` permission) |
| Use Envoy | People whose role has **Use assisted mapping** (`assist.use`). Administrators give it to roles in Admin › Roles and permissions, e.g. to the analyst role. |
| Create an integration from Envoy's draft | Also needs **Change integrations** (`integrations.edit`). The draft then waits for a checker. |

Envoy is **off** when Parley is installed. While it is off, the Envoy tab is hidden, every Envoy API call is refused, and people map fields and use the format directory by hand as before.

Every use is recorded in the audit log as `assist.used`, with the feature, the engine and whether sample values were sent. Settings changes are recorded as `assist.settings`, and connection tests as `assist.model_tested`.

## 2. Two engines

| | Built-in | Your own model |
|---|---|---|
| What it is | Rules inside Parley: the field matcher with its ISO 20022 and banking glossary, checks on the samples (date layouts, paise/cents, zero padding, lengths, upper-case codes) and a reader for plain-word rules | A language model your bank runs on its own server, inside its own network |
| Network | None | Only from Parley to your model server |
| Install | Nothing | A model server and a model, copied in (section 4) |
| Good at | Standard banking fields, abbreviations, common transforms | Unusual field names, free-text purposes, rules phrased in many different ways |

With your own model, Envoy **still starts with the built-in engine**. It asks the model only where the built-in engine is unsure:
- target fields below 70% confidence;
- rules the phrase reader didn't fully understand;
- gaps with no suggestion.

If the model can't be reached, Envoy shows the built-in suggestions with a note saying so.

## 3. Switching it on (Admin › Settings › Envoy)

1. Click **Set up and switch on**.
2. Choose the engine:
   - **Built-in:** click **Switch on Envoy**. Done.
   - **Our own language model:**
     1. **Model server:** Ollama, vLLM, llama.cpp server, LM Studio or another server with an OpenAI-compatible API. The usual address fills in.
     2. **Address of its API**, e.g. `http://llm.yourbank.internal:11434/v1`.
     3. **API key**, only if your server needs one. Enter the *name* of an environment variable, e.g. `PARLEY_ENVOY_KEY`, and set the key itself on the Parley server. The key is never stored in Parley's database.
     4. **Load models** lists the models on the server; pick one.
     5. **Test connection** asks the model one tiny question and shows the answer time.
     6. **Switch on Envoy.** Parley tests the connection again and switches Envoy on only if it works.
3. Give the **Use assisted mapping** permission to the roles that should have it.

### Safeguards you control

| Setting | Default | Effect |
|---|---|---|
| Send sample values to the model | Off | Off: only field names, types, lengths, mandatory flags and code lists are sent. On: one sample value per field is also sent, which helps with dates, amounts and codes. Whole messages are never sent. |
| Allow a model server outside our network | Off | Off: Parley refuses public addresses. Allowed are `localhost`, private and link-local IP addresses (10.x, 172.16–31.x, 192.168.x, 169.254.x), single-word host names, internal domains (`.local`, `.internal`, `.lan`, `.corp`, `.intranet`, `.home.arpa`) and names that resolve only to private addresses. Tick it only if your security team has approved an external service. |

Parley checks everything the model answers before anyone sees it:
- source fields must exist;
- transforms must be ones Parley knows;
- calculations must compile with Parley's safe calculator;
- unknown rule keys are dropped, and what was dropped is listed in the reason;
- confidences are capped at 95%, so a person always checks.

## 4. Running a model with no internet (air-gapped)

The steps follow one pattern: **download on an internet-connected machine, check, carry across through your approved transfer process, install inside.** Ask your security team which transfer process to use (approved media, a data diode, an internal artefact repository) and to scan the files.

### Choosing a model

- Use an **instruction-tuned ("instruct") model of about 7 to 14 billion parameters** that can answer in JSON. The Qwen 2.5 Instruct, Llama 3.1 Instruct and Mistral Instruct families work with OpenAI-compatible servers. Pick a current version when you install.
- **Check the model's licence with your legal team** before using it in production. Licences differ between model families.
- Record the model's name, version and checksum in your change record. Parley logs the model name with every use.

### Sizing (rough guide)

| Model size (4-bit quantised) | Memory | Without a GPU | With a GPU |
|---|---|---|---|
| 7–8B | about 6–8 GB RAM | works; a suggestion can take 10–60 seconds | a few seconds; 8 GB+ GPU memory |
| 13–14B | about 10–16 GB RAM | slow | 16 GB+ GPU memory recommended |

Envoy is used by a few analysts at a time, not on every message, so one modest server is usually enough. Messages never wait for the model: Envoy is only used while building integrations.

### Option A: Ollama (simplest)

On the connected machine:
1. Download the Ollama package for your server's operating system from Ollama's official download or release page.
2. Install it there and pull the model, e.g. `ollama pull qwen2.5:7b-instruct`.
3. Copy the model store: `~/.ollama/models` for your user, or `/usr/share/ollama/.ollama/models` when Ollama runs as a service. Alternatively, copy a single GGUF model file.

Inside the bank:
1. Install the Ollama package you carried across.
2. Put the model store in the same place, or import the GGUF file:
   - create a file named `Modelfile` containing `FROM ./your-model.gguf`;
   - run `ollama create bank-mapper -f Modelfile`.
3. Let Parley reach it: set `OLLAMA_HOST=0.0.0.0:11434` for the service, and allow only the Parley servers through the firewall.
4. Check with `ollama list`, then use `http://<server>:11434/v1` as the address in Parley.

### Option B: vLLM (GPU servers, higher throughput)

On the connected machine:
1. `docker pull vllm/vllm-openai:<version>`, then `docker save vllm/vllm-openai:<version> -o vllm.tar`.
2. Download the model's files (weights, tokenizer, config) into a folder from the model's official repository.

Inside the bank:
1. `docker load -i vllm.tar`.
2. Run it with the model folder mounted and offline mode on:
   ```
   docker run --gpus all -p 8000:8000 -v /models/qwen2.5-7b-instruct:/model \
     -e HF_HUB_OFFLINE=1 vllm/vllm-openai:<version> --model /model --served-model-name bank-mapper
   ```
3. Use `http://<server>:8000/v1` and the model name `bank-mapper` in Parley. To require a key, start vLLM with `--api-key` and give Parley the name of the environment variable that holds it.

### Option C: llama.cpp server (CPU-only, smallest footprint)

1. Build or download `llama-server` and a GGUF model file on the connected machine, then copy both across.
2. Inside the bank, run `llama-server -m /models/model.gguf --host 0.0.0.0 --port 8080`.
3. Use `http://<server>:8080/v1` in Parley.

### Network rules

- Allow **Parley → model server** on the model's port only.
- The model server needs **no outbound access** at all.
- Put the model server in the same zone as Parley, or in an internal tools zone, never in the DMZ.

## 5. Using Envoy

### The Envoy assistant (chat)

When Envoy is on, people with **Use assisted mapping** see an **Envoy** button at the bottom right of every screen. It opens a chat panel. Write what you want in plain words; Envoy finds the right action, answers with results you can click, and opens the right screen.

| Ask, for example | Envoy |
|---|---|
| show failed messages for td-channel-payments today | lists them; **Open in Messages** filters the list |
| why did this message fail? (with a message open) | explains the step that failed and what to do, with buttons |
| resend this message / resend failed messages for td-swift-mt103 | shows what will be resent and waits for **Confirm** |
| which SLAs are at risk? | breached, at-risk and met service levels |
| what is the business value this week? | totals per kind and in the reporting currency |
| what breaks if Core banking goes down? | integrations that stop, systems not updated, deliveries that retry |
| where is customer_name used? | where-used summary; **Open on the Map** |
| trace Doc.InstdAmt in td-swift-mt103 | the field's path back to the sending system |
| what's waiting for me? | your approvals and sign-offs |
| is change 12 safe? | the regression test of the change: what would differ on recent real messages |
| run the tests for td-swift-mt103 | the integration's saved test cases |
| convert INR paise to rupees, round to 2 decimals | the mapping rule, with a link to refine it on a sample |
| draft a new mapping | opens the mapping workbench |
| check td-card-settlement for new files now | runs the poller after you confirm |
| what can you do? | the list of actions your role allows |

Rules the assistant follows:
- **Your own permissions.** Envoy can only do what your role allows; it offers nothing else.
- **Changes need your confirmation.** Resends and poller runs are shown as a card with **Confirm** and **Cancel**. After you confirm, the browser calls Parley's normal API, so four-eyes rules and the audit log apply exactly as if you had clicked the button yourself.
- **No approvals by Envoy.** It can show what waits for you, but approving or rejecting stays a person's click in Approvals.
- **Built-in first, model second.** Common requests are understood by the built-in reader. If the bank's model is connected, it is asked only when the built-in reader doesn't recognise a request, and it sees only the request, the screen you are on and integration names, never message contents.

### Envoy on each screen

Small Envoy buttons (with the Envoy go-between mark: two points joined by an arc) appear wherever Envoy can help, only while Envoy is on:

| Screen | Button | What it does |
|---|---|---|
| Dashboard | SLAs at risk? · My pending work | asks Envoy in the chat |
| Messages | Ask Envoy | opens the chat with message suggestions |
| A failed message | Why did it fail? | Envoy explains the failure and offers next steps |
| Integrations list | Draft | opens the mapping workbench |
| An integration | Rule from words · Ask | rule workbench; chat about this integration |
| Map | Ask Envoy | what breaks, where used, lineage |
| Approvals | What's waiting for me? | asks Envoy in the chat |
| Format directory › gap analysis | Ask Envoy about the missing fields | suggestions to tick |
| An incident (Incidents) | Fix with Envoy | checks first, then proposes one fix to confirm (below) |

### Fix with Envoy (incidents)

On an open incident, Envoy looks at what went wrong, checks whether a fix would work, and proposes **one action**.
Nothing runs until the person confirms it, and it runs through the normal API with that person's own permissions
(Envoy never approves):

| Incident | Envoy checks | Envoy proposes |
|---|---|---|
| A value the target's character set can't carry (e.g. a Chinese name to SWIFT MT) | Suggests a spelling for each value (pinyin, ELOT 743, RTGS, Arabic names) | Save the spellings as fix rules and resend the message (`messages.resend`) |
| Delivery failed (target down, refused) | Test connection on the integration | Resend, only once the target answers again; otherwise it says the target still doesn't answer |
| A field the mapping reads stopped arriving | The drift finding's suggested replacement | Propose the mapping fix as a change request, approved by someone else (`integrations.edit`) |
| A polling source failing | Test connection | Run the poller now, once the source answers |

When Envoy is off, the incident still shows why and the likely fix, and says Envoy could fix it if switched on.

### The mapping workbench

- **Workbench › Draft a mapping** (Draft on the Integrations list, or **Workbench** in the chat panel):
  1. Paste or open a source sample.
  2. Paste a target sample, or pick a format from the directory.
  3. Click **Draft the mapping**. Rules at 85% or more are ticked for you; check the rest.
  4. Click **Copy ticked rules (YAML)**, or **Create draft integration…**, which sends the integration for approval.
- **Workbench › Rule from plain words** (Rule from words on an integration):
  1. Enter the target field and the rule in your own words.
  2. Optionally add a source sample, for the field names and a preview of the result.
  3. Copy the rule into the integration.
- **Format directory › a gap analysis › Ask Envoy about the missing fields:** tick the suggestions you accept. They replace the TODO values when you create the draft integration.

Examples the built-in reader understands:

| You write | Envoy writes |
|---|---|
| convert INR paise to rupees, round to 2 decimals | `calc: "round({AmountPaise} / 100, 2)"` |
| AmountPaise to SGD using fx-rates, round to 2 decimals | `calc: "round({AmountPaise} * ref('fx-rates', 'rate', {Currency}, 'SGD'), 2)"` |
| add 9% GST to Fee and round to nearest 0.05 | `calc: "round_to({Fee} * (1 + 9 / 100), 0.05)"` |
| look up BranchCode in table branch-bic column bic, reject if not found | `lookup_table: {table: branch-bic, column: bic, on_missing: reject}` |
| from AcctNo, pad to 12 with zeros, required | `transform: pad:12:0`, `required: true` |
| value date from DD/MM/YYYY to YYYY-MM-DD | `transform: date:%d/%m/%Y->%Y-%m-%d` |
| join FirstName and LastName with a space, upper case, first 35 characters | `from: [FirstName, LastName]`, `join: " "`, `transform: [upper, max:35]` |
| always SHAR | `value: SHAR` |

Words the reader doesn't understand are listed and lower the confidence; Envoy never guesses silently.

## 6. API

| Method | Path | Who |
|---|---|---|
| GET | `/api/v1/assist/status` | anyone signed in (is Envoy on, can I use it) |
| GET, PUT | `/api/v1/assist/settings` | administrators |
| POST | `/api/v1/assist/models`, `/api/v1/assist/test` | administrators (list models, test a connection; nothing saved) |
| POST | `/api/v1/assist/chat` | `assist.use` (one request in plain words; answers with text, results, buttons or a change to confirm) |
| POST | `/api/v1/assist/draft-mapping` | `assist.use` |
| POST | `/api/v1/assist/draft-integration` | `assist.use` + `integrations.edit` (sent for approval) |
| POST | `/api/v1/assist/rule` | `assist.use` |
| GET | `/api/v1/assist/gaps/{comparison}` | `assist.use` |
| GET | `/api/v1/incidents/{INC…}/fix` | anyone who sees incidents (`messages.view`); `envoy` in the answer says whether Fix with Envoy is offered to them |

## 7. Questions banks ask

- **Does Parley send our data to the internet?** No. The built-in engine uses no network. With your own model, Parley talks only to the address you set, and refuses public addresses unless an administrator allows them.
- **Can the model change an integration?** No. It only proposes rules. A maker ticks them, a checker approves the change, and both are in the audit log.
- **What if the model is wrong?** Every answer is checked against the real fields and Parley's rule language, and shown with a confidence and a reason. Low-confidence rules are not ticked.
- **What if the model server is down?** Envoy shows the built-in suggestions and says the model wasn't reachable. Message processing never depends on Envoy.
