"""Integration configuration schema.

One integration = one YAML/JSON file in the integrations directory.
Secrets are never written in these files: every secret is referenced by the
NAME of an environment variable (fields ending in `_env`).
"""
from __future__ import annotations

from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Format = Literal["json", "xml", "csv", "txt", "yaml", "xlsx", "x12", "edifact", "tradacoms", "hl7", "cobol", "pdf", "docx", "image"]


from .tlsconf import TlsConfig  # noqa: E402


class AuthConfig(BaseModel):
    """Used both for verifying inbound calls and for authenticating outbound calls.

    type:
      none
      api_key                   header + key_env
      basic                     username + password_env
      bearer                    token_env (static token)
      jwt                       inbound: verify (secret_env | public_key_env | jwks_url, algorithms, audience, issuer)
                                outbound: sign a token with secret_env (claims, expires_in)
      oauth2                    inbound: verify bearer as JWT via jwks_url, or via introspection_url
      oauth2_client_credentials outbound: token_url + client_id + client_secret_env (+ scope, audience)
    """
    model_config = ConfigDict(extra="allow")

    type: Literal["none", "api_key", "basic", "bearer", "jwt", "oauth2", "oauth2_client_credentials"] = "none"
    header: str = "X-API-Key"
    key_env: Optional[str] = None
    username: Optional[str] = None
    password_env: Optional[str] = None
    token_env: Optional[str] = None
    secret_env: Optional[str] = None
    public_key_env: Optional[str] = None
    jwks_url: Optional[str] = None
    algorithms: list[str] = ["HS256"]
    audience: Optional[str] = None
    issuer: Optional[str] = None
    claims: dict[str, Any] = {}
    expires_in: int = 300
    required_scopes: list[str] = []
    introspection_url: Optional[str] = None
    token_url: Optional[str] = None
    client_id: Optional[str] = None
    client_secret_env: Optional[str] = None
    scope: Optional[str] = None


class PollSchedule(BaseModel):
    """Polled sources at set times instead of every N seconds (roadmap item 18), e.g. the statement file at 18:00."""
    model_config = ConfigDict(extra="forbid")
    at: list[str] = Field(min_length=1)          # times of day, HH:MM in timezone
    days: list[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]] = [
        "mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    timezone: str = "Asia/Singapore"
    catch_up_minutes: int = Field(default=120, ge=0, le=1440)   # a slot missed while no server ran: run this late

    @field_validator("at")
    @classmethod
    def _times(cls, v):
        import re as _re
        for t in v:
            if not _re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
                raise ValueError(f"schedule.at: '{t}' is not a time of day HH:MM")
        return sorted(set(v))

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v):
        from zoneinfo import ZoneInfo
        try:
            ZoneInfo(v)
        except Exception:  # noqa: BLE001
            raise ValueError(f"schedule.timezone: unknown time zone '{v}'") from None
        return v


class Endpoint(BaseModel):
    """Where messages come from (inbound) or go to (outbound)."""
    model_config = ConfigDict(extra="allow")

    type: Literal["http", "kafka", "rabbitmq", "database", "folder", "sftp", "email", "http_poll", "none"] = "http"
    system: Optional[str] = Field(default=None, max_length=120)   # the system on the other side, e.g. "SAP S/4HANA"
    auth: AuthConfig = AuthConfig()
    # polling sources (database, folder, email, http_poll): how often to look for new data
    every_seconds: int = Field(default=60, ge=5)
    schedule: Optional[PollSchedule] = None   # instead of every_seconds: at set times (item 18)
    # database (credentials only via an environment variable holding the SQLAlchemy URL)
    dsn_env: Optional[str] = None
    query: Optional[str] = None          # inbound: SELECT ... WHERE id > :last ORDER BY id
    watermark: Optional[str] = None      # inbound: column whose highest value is remembered (:last)
    batch: bool = True                   # inbound: all rows in one message (rows[*]) or one message per row
    after_success: Optional[str] = None  # inbound: SQL run per row after its message was stored (:column values)
    table: Optional[str] = None          # outbound: schema.table to write into
    rows_path: Optional[str] = None      # outbound: where the rows are in the output (default rows / root list)
    mode: Literal["insert", "upsert"] = "insert"
    key: list[str] = []                  # outbound upsert: key columns
    # folder (a local or mounted share under an allowed root; ERPs that exchange files)
    path: Optional[str] = None
    pattern: str = "*"
    filename: str = "{timestamp}-{correlation_id}.{ext}"
    archive: str = "processed"           # inbound: subfolder for files read; failed ones go to "failed"
    min_age_seconds: int = Field(default=2, ge=0)
    # sftp (a partner's or ERP's SFTP server; also uses path, pattern, archive, min_age_seconds, filename,
    # username_env and password_env above): see connectors/sftp.py
    sftp_host: Optional[str] = None
    sftp_port: int = Field(default=22, ge=1, le=65535)
    host_key: Optional[str] = None       # the server's public key or SHA256 fingerprint (required)
    private_key_env: Optional[str] = None
    private_key_passphrase_env: Optional[str] = None
    checksum_file: bool = False          # outbound: also write <name>.sha256
    # email (IMAP over TLS)
    imap_host: Optional[str] = None
    imap_port: int = 993
    username_env: Optional[str] = None
    password_env: Optional[str] = None
    mailbox: str = "INBOX"
    allowed_senders: list[str] = []      # addresses or @domains; required: mail from anyone else is ignored
    attachment_pattern: str = "*"
    processed_mailbox: Optional[str] = None
    # http_poll (pull from a partner or SaaS API, page by page)
    items: Optional[str] = None          # where the records are in each page (e.g. data or results)
    next: Optional[str] = None           # where the next page's URL is (e.g. links.next or @odata.nextLink)
    since_param: Optional[str] = None    # query parameter for "changed since last run"
    max_pages: int = Field(default=50, ge=1, le=1000)
    # http
    url: Optional[str] = None
    method: str = "POST"
    headers: dict[str, str] = {}
    tls: Optional[TlsConfig] = None      # http / http_poll: client certificate (mTLS) and private CA (item 47)
    # kafka
    bootstrap_servers: Optional[str] = None
    topic: Optional[str] = None
    group_id: Optional[str] = None
    # rabbitmq
    amqp_url_env: Optional[str] = None
    queue: Optional[str] = None
    exchange: str = ""
    routing_key: Optional[str] = None
    # MQ reply (request/response over queues)
    reply_topic: Optional[str] = None
    reply_queue: Optional[str] = None


class FormatSpec(BaseModel):
    format: Format = "json"
    options: dict[str, Any] = {}


class XsltSpec(BaseModel):
    pre: Optional[str] = None      # applied to the XML source before parsing
    post: Optional[str] = None     # applied to the XML output after serializing
    params: dict[str, Any] = {}


class ResponseSpec(BaseModel):
    """How to transform the target system's response before handing it back to the caller."""
    enabled: bool = True
    source: FormatSpec = FormatSpec()
    target: FormatSpec = FormatSpec()
    mapping: Optional[dict[str, Any]] = None
    xslt: XsltSpec = XsltSpec()


class Retention(BaseModel):
    payload_days: Optional[int] = Field(default=None, ge=1)   # delete stored payloads after N days (keep metadata)
    message_days: Optional[int] = Field(default=None, ge=1)   # delete whole messages after N days


class RetryPolicy(BaseModel):
    """Scheduled delivery retries after the immediate retries fail. 0 = off."""
    max_attempts: int = Field(default=0, ge=0, le=50)
    backoff_seconds: int = Field(default=60, ge=5)
    max_backoff_seconds: int = Field(default=3600, ge=5)


class QueuePolicy(BaseModel):
    """Accept now, process from the queue (roadmap item 48): the caller gets 202 with the message id at once, and
    messages are processed by every instance from a queue in the database. Off by default: the caller then waits
    for the transformed reply, as before."""
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    priority: int = Field(default=5, ge=1, le=9)              # 1 first (e.g. payments) ... 9 last (reports)
    rate_per_second: Optional[float] = Field(default=None, gt=0, le=10000)   # to this integration's target
    order_by: Optional[str] = None       # path in the message (e.g. account.id): same value, processed in order
    max_depth: Optional[int] = Field(default=None, ge=1)     # messages waiting for this integration before 429


class ControlTotal(BaseModel):
    """A sum that must be the same before and after the mapping, e.g. the amount of every accepted record."""
    model_config = ConfigDict(extra="forbid")

    name: str
    input: str                 # path in the source, e.g. rows[*].amount (CSV), records[*].amt (JSON lines)
    output: str                # path in the output, e.g. rows[*].Amount


class ExpectReply(BaseModel):
    """This integration's messages get a reply later, on another integration (roadmap item 18): e.g. a pain.001 is
    answered by a pain.002 quoting its GrpHdr.MsgId."""
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1)            # path in the output sent that the reply will quote, e.g. GrpHdr.MsgId
    within_minutes: int = Field(default=1440, ge=1, le=43200)


class ReplyFor(BaseModel):
    """This integration receives replies to another integration's messages and links them."""
    model_config = ConfigDict(extra="forbid")
    integration: str = Field(pattern=r"^[a-zA-Z0-9_\-]{2,64}$")     # the integration that sent the originals
    key: str = Field(min_length=1)            # path in the reply that quotes the original's key
    status: Optional[str] = None              # path of the reply's status, e.g. OrgnlGrpInfAndSts.GrpSts
    accepted: list[str] = []                  # final, accepted (e.g. ACCP, ACSC)
    rejected: list[str] = []                  # final, rejected (e.g. RJCT)
    on_unmatched: Literal["keep", "reject"] = "keep"


class DependsOn(BaseModel):
    """A step that must go first (roadmap item 18): this integration's message waits until every record it refers
    to (key) has been delivered by the other integration, found there by matches. E.g. contacts wait for their
    accounts: key contacts[*].account_id, matches accounts[*].id on crm-accounts."""
    model_config = ConfigDict(extra="forbid")
    integration: str = Field(pattern=r"^[a-zA-Z0-9_\-]{2,64}$")     # the step that must go first
    key: str = Field(min_length=1)            # path(s) in this message's input: what it refers to
    matches: str = Field(min_length=1)        # path(s) in the other integration's input: the same value there
    within_minutes: int = Field(default=1440, ge=1, le=43200)
    on_timeout: Literal["fail", "release"] = "fail"


class EchoOf(BaseModel):
    """Two-way sync without echoes (roadmap item 50): this integration carries changes from system B back to A,
    and `integration` carries A's changes to B. A record coming back from B with the same key and the same values
    that integration delivered to B within the window is Parley's own change returning: it is recorded with status
    `echo` and not delivered to A again. key and fields are paths in A's shape (the other integration's input and
    this one's output)."""
    model_config = ConfigDict(extra="forbid")
    integration: str = Field(pattern=r"^[a-zA-Z0-9_\-]{2,64}$")
    key: str
    fields: list[str] = Field(min_length=1)
    within_minutes: int = Field(default=60, ge=1, le=10080)


class ApiDefinition(BaseModel):
    """The partner's published definition of the API this integration calls or polls (roadmap item 39): OpenAPI
    (2.0 or 3.x, JSON or YAML) or WSDL, fetched every night from an address approved with the integration, or
    uploaded by hand in installations without internet access. Compared with the version the integration was built
    on, so a change is found before a message fails."""
    model_config = ConfigDict(extra="forbid")
    url: Optional[str] = Field(default=None, pattern=r"^https?://\S+$")   # none: uploaded in Quality checks › Schema drift
    operation: Optional[str] = None      # "POST /orders" (OpenAPI) or "CreateOrder" (WSDL); none: every operation
    secret: Optional[str] = None         # name of the secret holding a token, sent as the header below
    header: str = "Authorization"        # with Authorization the token is sent as "Bearer <token>"


class Compensate(BaseModel):
    """The undo when a later step fails (roadmap item 18): this integration's delivered output goes through the
    named integration (e.g. a cancellation) when another route of the same message gives up (route_failed), or
    only when an operator asks for it (manual)."""
    model_config = ConfigDict(extra="forbid")
    integration: str = Field(pattern=r"^[a-zA-Z0-9_\-]{2,64}$")
    when: Literal["route_failed", "manual"] = "route_failed"


class MergeClose(BaseModel):
    """When a merge window closes: whichever comes first."""
    model_config = ConfigDict(extra="forbid")
    every_minutes: Optional[int] = Field(default=60, ge=1, le=10080)    # null: only the other conditions
    at: list[str] = []                       # times of day, HH:MM in timezone, e.g. ["18:00"]
    timezone: str = "Asia/Singapore"
    max_messages: int = Field(default=10000, ge=1, le=1_000_000)
    max_mb: float = Field(default=50, gt=0, le=1024)
    idle_minutes: Optional[int] = Field(default=None, ge=1, le=10080)

    @field_validator("at")
    @classmethod
    def _times(cls, v):
        import re as _re
        for t in v:
            if not _re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
                raise ValueError(f"merge.close.at: '{t}' is not a time of day HH:MM")
        return v

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v):
        from zoneinfo import ZoneInfo
        try:
            ZoneInfo(v)
        except Exception:  # noqa: BLE001
            raise ValueError(f"merge.close.timezone: unknown time zone '{v}'") from None
        return v


class MergeField(BaseModel):
    """One column of a summary: the group's value (from) or an aggregate over its records."""
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    to: str = Field(min_length=1)
    from_: Optional[str] = Field(default=None, alias="from")     # first value in the group
    count: Optional[bool] = None                                  # number of records
    sum: Optional[str] = None
    avg: Optional[str] = None
    min: Optional[str] = None
    max: Optional[str] = None
    last: Optional[str] = None
    round: Optional[int] = Field(default=None, ge=0, le=10)

    def kind(self) -> tuple[str, str | None]:
        kinds = [(k, getattr(self, k)) for k in ("from_", "sum", "avg", "min", "max", "last") if getattr(self, k)]
        if self.count:
            kinds.append(("count", None))
        if len(kinds) != 1:
            raise ValueError(f"merge.fields '{self.to}': give exactly one of from, count, sum, avg, min, max, last")
        k, v = kinds[0]
        return ("from" if k == "from_" else k), v


class MergePolicy(BaseModel):
    """Merge many messages into one output (roadmap item 18): each message is checked and mapped as usual, its
    record waits in a merge window, and when the window closes one file (a list, or a summary per group) is
    delivered. Every value here is the default; change any of them per integration."""
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    close: MergeClose = MergeClose()
    items: Optional[str] = None          # records within each mapped message, e.g. rows[*]; null: one record each
    output_items: str = Field(default="rows", pattern=r"^[A-Za-z_][\w.\-]*$")
    group_by: list[str] = []
    fields: list[MergeField] = []        # empty: list every record; else one summary row per group
    sort_by: list[str] = []              # a leading '-' sorts descending
    header: dict[str, Any] = {}          # fixed values or $window.id / .opened_at / .closed_at / .count
    on_empty: Literal["skip", "send"] = "skip"

    @field_validator("fields")
    @classmethod
    def _fields(cls, v):
        for f in v:
            f.kind()
        return v


class LargeFilePolicy(BaseModel):
    """Very large files (roadmap item 20): read record by record in chunks, with a checkpoint after each chunk so a
    stopped or failed file resumes from the last good chunk. Every value below is the default and can be changed
    per integration (through maker-checker, like any other change)."""
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    chunk_records: int = Field(default=10000, ge=1, le=10_000_000)     # records per chunk
    on_bad_record: Literal["skip_and_report", "reject_file"] = "skip_and_report"
    max_bad_percent: float = Field(default=0.1, ge=0, le=100)          # stop above this share of bad records
    max_bad_records: Optional[int] = Field(default=None, ge=0)         # and/or above this number (none: no limit)
    max_record_bytes: int = Field(default=1_048_576, ge=64)            # a longer record is a bad record
    deliver: Literal["when_complete", "as_processed"] = "when_complete"   # as_processed: chunk by chunk (API targets)
    duplicate_files: Literal["refuse", "flag", "allow"] = "refuse"     # same content (SHA-256) as an earlier file
    delivery_retries: int = Field(default=5, ge=0, le=50)              # per chunk, with back-off, then pause
    control_totals: list[ControlTotal] = []
    record_element: Optional[str] = None       # XML sources: the repeating element, e.g. Ntry
    output_record_element: Optional[str] = None   # XML targets: the repeating element in the output
    json_output: Literal["lines", "document"] = "lines"   # JSON targets: JSON lines, or one document (json_items)
    json_items: str = "rows"                   # JSON targets, document: the list that collects every record
    done_marker: Optional[str] = None          # folder / SFTP: only pick up <file><done_marker>, e.g. ".done"
    require_checksum: bool = False             # folder / SFTP: only pick up a file that has <file>.sha256
    keep_days: int = Field(default=7, ge=0, le=3650)   # how long the output and error report are kept


class SchemaRef(BaseModel):
    """An XSD or JSON Schema held inline in the config, so the approved config fingerprint covers it."""
    type: Literal["xsd", "json_schema"]
    content: str = Field(min_length=1)
    name: Optional[str] = None            # original file name, for display only


RULE_CHECKS = ("required", "positive", "min", "max", "in", "not_in", "regex", "max_length", "min_length",
               "iso_currency", "iban", "bic", "ifsc", "date", "numeric")


class BusinessRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str = Field(min_length=1)       # path, e.g. batch.payments[*].amount
    check: Literal[RULE_CHECKS]            # type: ignore[valid-type]
    value: Any = None                      # limit, list, pattern or date format, depending on the check
    on: Literal["input", "output"] = "input"
    message: Optional[str] = None          # shown to the sender instead of the default text

    @model_validator(mode="before")
    @classmethod
    def _yaml_on(cls, data):
        # YAML 1.1 reads an unquoted `on:` key as true: take it as the `on` it was meant to be
        if isinstance(data, dict) and True in data and "on" not in data:
            data = {("on" if k is True else k): v for k, v in data.items()}
        return data


class Validation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["reject", "warn"] = "reject"     # warn = record the problem but still process
    input_schema: Optional[SchemaRef] = None
    output_schema: Optional[SchemaRef] = None
    rules: list[BusinessRule] = []


class Duplicates(BaseModel):
    """Reject (or flag) a message whose key fields match one already accepted within the window."""
    model_config = ConfigDict(extra="forbid")
    fields: list[str] = []                 # input paths that together identify a message, e.g. batch.id
    window_minutes: int = Field(default=1440, ge=1, le=60 * 24 * 90)
    action: Literal["reject", "warn"] = "reject"
    fuzzy: list[str] = []                  # input paths compared by similarity (names, addresses), not exactly
    fuzzy_threshold: int = Field(default=92, ge=50, le=100)
    fuzzy_across_scripts: bool = False     # 张伟 also a duplicate of Zhang Wei (roadmap item 57.3)


class DocumentReview(BaseModel):
    """PDF and scanned documents: when a person checks the extracted fields before processing continues."""
    model_config = ConfigDict(extra="forbid")
    when: Literal["always", "uncertain", "never"] = "uncertain"   # uncertain: something missing, OCR or AI


class Metric(BaseModel):
    """A business measure taken from each processed message (roadmap item 31), e.g. payments and their value.
    With `items`, every item counts once and amount/currency are read inside each item."""
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(min_length=1, max_length=40)       # shown on the dashboard: Payments, Invoices, Orders…
    items: Optional[str] = None                          # e.g. batch.payments[*]; none: the message counts once
    amount: Optional[str] = None                         # path (inside each item when items is set)
    currency: Optional[str] = None                       # path to an ISO 4217 code
    currency_code: Optional[str] = Field(default=None, pattern=r"^[A-Z]{3}$")   # fixed currency
    side: Literal["input", "output"] = "output"


DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class SlaArrival(BaseModel):
    """'The payment file must arrive by 10:00 on working days.'"""
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    by: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")              # HH:MM, local time
    days: list[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]] = ["mon", "tue", "wed", "thu", "fri"]
    timezone: str = "Asia/Singapore"
    min_messages: int = Field(default=1, ge=1, le=100000)              # how many must have arrived
    warn_minutes: int = Field(default=30, ge=0, le=720)                # amber this long before the deadline


class Regression(BaseModel):
    """Regression testing (roadmap item 28): output paths to leave out when comparing, e.g. a timestamp."""
    model_config = ConfigDict(extra="forbid")
    ignore: list[str] = Field(default_factory=list, max_length=100)


class Sla(BaseModel):
    """Business service levels (roadmap item 30)."""
    model_config = ConfigDict(extra="forbid")
    deliver_within_minutes: Optional[float] = Field(default=None, gt=0, le=10080)   # received → done
    warn_percent: int = Field(default=80, ge=1, le=99)                 # amber when this much of the time is used
    arrivals: list[SlaArrival] = []


class Route(BaseModel):
    """Send the message (or each item of it) on to another integration (roadmap item 18)."""
    model_config = ConfigDict(extra="forbid")
    to: str = Field(pattern=r"^[a-zA-Z0-9_\-]{2,64}$")    # integration id
    name: str = ""
    when: Optional[str] = None      # calculation-style condition on the message, e.g. "{order.country} == 'SG'"


class Routing(BaseModel):
    model_config = ConfigDict(extra="forbid")
    split: Optional[str] = None     # e.g. "orders[*]": each item becomes its own message (header kept)
    mode: Literal["all", "first"] = "all"         # all matching routes, or only the first one that matches
    on_no_route: Literal["reject", "ignore"] = "reject"
    routes: list[Route] = []


# what a mapping field rule may say (anything else is refused rather than silently ignored)
FIELD_RULE_KEYS = frozenset({"to", "from", "value", "calc", "default", "join", "required", "prepare", "transform",
                             "lookup", "lookup_table", "lookup_api", "lookup_db", "note", "description"})


def unknown_mapping_keys(integ: "Integration") -> list[str]:
    """Keys a mapping rule may not use (checked when a change is proposed; a running configuration keeps running)."""
    import difflib
    out = []
    for section in (integ.mapping, integ.response.mapping if integ.response else None):
        for rule in ((section or {}).get("fields") or []) if isinstance(section, dict) else []:
            odd = set(rule) - FIELD_RULE_KEYS
            if odd:
                hints = [f"'{k}'" + (f" (did you mean '{m[0]}'?)" if (m := difflib.get_close_matches(
                    k, FIELD_RULE_KEYS, 1, 0.6)) else "") for k in sorted(odd)]
                out.append(f"mapping field '{rule.get('to')}': unknown key {', '.join(hints)}")
    return out


class Integration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-zA-Z0-9_\-]{2,64}$")
    name: str
    tenant: str = "default"
    description: str = ""
    enabled: bool = True
    inbound: Endpoint = Endpoint()
    outbound: Endpoint = Endpoint(type="none")
    source: FormatSpec = FormatSpec()
    target: FormatSpec = FormatSpec()
    mapping: Optional[dict[str, Any]] = None
    xslt: XsltSpec = XsltSpec()
    response: Optional[ResponseSpec] = None
    store_payloads: bool = True
    mask_fields: list[str] = []    # keys whose values are masked in the stored copy (PII)
    protect_fields: list[str] = []  # keys whose values are encrypted in stored copies and shown masked (item 32)
    protect_show: Literal["last4", "first2last4", "none"] = "last4"   # how protected values are shown
    require_repair_approval: bool = False   # edited messages need a second person's approval before resend
    retention: Retention = Retention()      # overrides the global retention defaults
    retry: RetryPolicy = RetryPolicy()      # scheduled retries, then dead-letter queue
    queue: QueuePolicy = QueuePolicy()      # accept now, process from the queue (item 48)
    large_file: LargeFilePolicy = LargeFilePolicy()   # very large files, chunk by chunk (item 20)
    merge: MergePolicy = MergePolicy()                # many messages into one output (item 18)
    expect_reply: Optional[ExpectReply] = None        # a reply will come later, on another integration (item 18)
    reply_for: Optional[ReplyFor] = None              # this integration receives replies to another's messages
    depends_on: list[DependsOn] = []                  # steps that must be delivered first (item 18)
    compensate: Optional[Compensate] = None           # the undo when another route gives up (item 18)
    api_definition: Optional[ApiDefinition] = None    # the partner's OpenAPI / WSDL, watched for changes (item 39)
    echo_of: Optional[EchoOf] = None                  # two-way sync: don't send Parley's own change back (item 50)
    validation: Validation = Validation()   # schemas and business rules
    duplicates: Duplicates = Duplicates()   # duplicate detection
    reference_tables: dict[str, Any] = {}   # small inline tables for lookup_table / ref(); big ones live in Parley
    extends: Optional[str] = None           # partner template this integration is based on (roadmap item 21)
    template: bool = False                  # a template only: never receives messages itself
    directory: dict = {}                    # format-directory family per side, e.g. {target: "iso-20022-pain-001"}
                                            # (with an optional "@version"); used for format version impact (item 39)
    params: dict[str, Any] = {}             # per-partner values, used in mappings as $params.name
    routing: Optional[Routing] = None       # one-to-many / content-based routing (roadmap item 18)
    document_review: DocumentReview = DocumentReview()   # PDF sources: person checks the extracted fields
    metrics: list[Metric] = []              # business measures for the business dashboard (roadmap item 31)
    sla: Optional[Sla] = None                # service levels: delivery time, arrival deadlines (roadmap item 30)
    regression: Optional[Regression] = None  # what to ignore when testing a change on stored messages (item 28)

    @field_validator("mapping")
    @classmethod
    def _mapping_shape(cls, v):
        if v is None:
            return v
        allowed = {"mode", "fields", "rename", "drop", "wrap", "filter", "name_from", "unwrap"}
        unknown = set(v) - allowed
        if unknown:
            raise ValueError(f"Unknown mapping keys: {sorted(unknown)} (allowed: {sorted(allowed)})")
        for rule in v.get("fields") or []:
            if "to" not in rule:
                raise ValueError(f"Each mapping field needs 'to': {rule}")
        return v

    def request_spec(self) -> dict:
        return {
            "id": self.id,
            "source": self.source.model_dump(),
            "target": self.target.model_dump(),
            "mapping": self.mapping,
            "xslt": self.xslt.model_dump(),
            "reference_tables": self.reference_tables,
            "params": self.params,
        }

    def response_spec(self) -> dict | None:
        if not self.response or not self.response.enabled:
            return None
        r = self.response
        return {"source": r.source.model_dump(), "target": r.target.model_dump(),
                "mapping": r.mapping, "xslt": r.xslt.model_dump(), "reference_tables": self.reference_tables,
                "params": self.params}


# ------------------------------------------------------------------ reconciliation (roadmap item 50)
class ReconSide(BaseModel):
    """Where one system's records come from."""
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)          # e.g. "Core banking"
    type: Literal["database", "api", "messages", "upload"]
    dsn_env: Optional[str] = None                           # database: secret with the SQLAlchemy URL
    query: Optional[str] = None                             # database: one read-only SELECT
    url: Optional[str] = Field(default=None, pattern=r"^https?://\S+$")   # api: GET, JSON
    secret: Optional[str] = None                            # api: secret with a token
    header: str = "Authorization"                           # api: "Bearer <token>" with Authorization
    next: Optional[str] = None                              # api: path of the next-page link in the reply
    integration: Optional[str] = None                       # messages: what Parley received or delivered
    use: Literal["input", "output"] = "output"              # messages: the input or the transformed output
    days: int = Field(default=30, ge=1, le=3650)            # messages: how far back
    items: Optional[str] = None                             # where the records are (rows[*] / a list root by default)

    @model_validator(mode="after")
    def _needs(self):
        need = {"database": ("dsn_env", "query"), "api": ("url",), "messages": ("integration",), "upload": ()}[self.type]
        missing = [n for n in need if not getattr(self, n)]
        if missing:
            raise ValueError(f"a {self.type} side needs {', '.join(missing)}")
        if self.type == "database" and not str(self.query).lstrip().lower().startswith(("select", "with")):
            raise ValueError("the query must be a SELECT")
        return self


class ReconField(BaseModel):
    model_config = ConfigDict(extra="forbid")
    left: str
    right: Optional[str] = None                             # default: same name as left
    compare: Literal["auto", "text", "number", "date"] = "auto"
    tolerance: float = Field(default=0, ge=0)               # number: absolute difference; date: days
    ignore_case: bool = False
    rule: Literal["report", "left", "right", "newest", "ask"] = "ask"   # who wins when they differ


class ReconMissing(BaseModel):
    model_config = ConfigDict(extra="forbid")
    only_left: Literal["report", "copy"] = "report"         # copy: create it in the right system
    only_right: Literal["report", "copy"] = "report"


class ReconResync(BaseModel):
    """Fixes go out as normal messages: the winning system's record (as JSON) through an integration that updates
    the other system."""
    model_config = ConfigDict(extra="forbid")
    to_right: Optional[str] = None
    to_left: Optional[str] = None
    auto: bool = False                                      # send decided fixes right after each run


class Reconciliation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    left: ReconSide
    right: ReconSide
    key: dict[Literal["left", "right"], Union[str, list[str]]]
    fields: list[ReconField] = []
    updated: Optional[dict[Literal["left", "right"], str]] = None   # newest-wins: the "last changed" field per side
    missing: ReconMissing = ReconMissing()
    resync: ReconResync = ReconResync()
    schedule: Optional[PollSchedule] = None
    max_differences: int = Field(default=5000, ge=10, le=50000)

    @model_validator(mode="after")
    def _check(self):
        if set(self.key) != {"left", "right"}:
            raise ValueError("key needs left and right")
        kl = self.key["left"] if isinstance(self.key["left"], list) else [self.key["left"]]
        kr = self.key["right"] if isinstance(self.key["right"], list) else [self.key["right"]]
        if len(kl) != len(kr) or not kl:
            raise ValueError("key: left and right need the same number of fields")
        if any(f.rule == "newest" for f in self.fields) and not (self.updated and set(self.updated) == {"left", "right"}):
            raise ValueError("rule newest needs updated: {left: <field>, right: <field>}")
        if self.schedule and "upload" in (self.left.type, self.right.type):
            raise ValueError("an uploaded side can't run on a schedule")
        return self
