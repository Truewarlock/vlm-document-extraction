# Scaling plan

How this app could grow from one PC to a distributed, partitioned system, and when each step is worth taking. This is a proposal: none of it is built.

## 1. Summary

- **The GPU is the first throughput limit.** Extraction takes seconds, while every other step takes milliseconds. Extraction keeps no state, so adding GPU workers is the main way to scale.
- **The interface is the first thing to feel slow.** The Documents page loads every document on every redraw. That can be fixed on one PC.
- **Partition by tenant** (a person, household or company). Search, totals and duplicate checks all stay within one tenant, so each query touches one partition.
- **Use PostgreSQL for both data and the job queue**, and object storage for files. Kafka, Kubernetes and a separate search engine are not needed at the sizes considered here.
- **Do only phase 0 for now.** Later phases have triggers in section 7. Version 1 in [PLAN.md](PLAN.md) comes first: accuracy is still unmeasured, and scaling multiplies mistakes too.

## 2. Where the current design stops

### Measurements

Taken on 26 December 2026 on the target PC (RTX 2070 SUPER, 8 GB).

**Extraction:** 5.1 s per document with the model loaded. This is from only two documents, so treat it as a rough figure.

**Database:** synthetic documents with 8 items each, one run per size.

| Query | 1,000 docs | 10,000 docs | 50,000 docs |
|---|---:|---:|---:|
| Load all documents (`search("")`) | 90 ms | 884 ms | 5,627 ms |
| Search for two words | 1 ms | 2 ms | 9 ms |
| Totals (`spending`) | 4 ms | 30 ms | 97 ms |
| Change check (`version`) | 0.2 ms | 1.2 ms | 6.5 ms |
| Possible duplicates | 2 ms | 15 ms | not measured |

SQLite itself copes well. The slow case is loading everything, with one extra query per document for its items.

### Blockers in the code

| Today | Problem with several machines | Where |
|---|---|---|
| Pending documents are listed, not claimed | Two pipelines process the same document twice | `pipeline.py`, `process_all` |
| Database is a local SQLite file | One writer at a time, and WAL mode does not work over a network share | `storage.py` |
| Files are stored by absolute local path | Other machines cannot open them | `documents.file_path` |
| Work arrives through a watched folder | Only one machine sees the folder | `ingest.py` |
| Content hash is unique across all data | Two tenants could not store the same file | `documents.file_hash` |
| No users or tenants | Nothing to partition or protect by | whole schema |
| "Pipeline is off" uses a local file lock | Cannot see workers on other machines | `presence.py` |
| Failed extraction retries immediately, in memory | A crash between attempts loses the count | `pipeline.py`, `process` |

### What already helps

- Files are identified by SHA-256, which makes repeated uploads safe.
- `prepare`, `extract` and `validate` keep no state between documents.
- All SQL is in `storage.py`, and `Pipeline` receives its storage and extractor as arguments.
- Model runs are logged with model and prompt version, and a model run cannot overwrite a human review.

## 3. Capacity

GPUs needed if work arrives evenly and each GPU is busy 60% of the time:

| Documents per day | At 5 s each | At 15 s each |
|---:|---:|---:|
| 1,000 | 1 | 1 |
| 10,000 | 1 | 3 |
| 100,000 | 10 | 29 |
| 1,000,000 | 99 | 290 |

The 15 s column allows for longer documents and retries. Peaks need more GPUs or a longer wait.

**People may become the limit before GPUs do.** At 10,000 documents a day, with 20% sent to review and 30 seconds per review, reviewing takes about 17 hours of work every day. These percentages are assumptions. Better accuracy may therefore be worth more than more hardware.

## 4. Target design

```mermaid
flowchart LR
    U[Web interface or folder agent] --> A[API]
    A -->|file| O[(Object storage)]
    A -->|document + job, one transaction| P[(PostgreSQL, partitioned by tenant)]
    P -->|claim job| W1[Worker + GPU]
    P -->|claim job| W2[Worker + GPU]
    O --> W1
    O --> W2
    W1 -->|result| P
    W2 -->|result| P
```

| Part | Choice | Why |
|---|---|---|
| Database | PostgreSQL | Concurrent writers, built-in partitioning, full-text search |
| Queue | A `jobs` table in the same database | A document and its job are saved together or not at all |
| Files | S3-compatible storage, key `tenant_id/sha256.ext` | Reachable from every worker, and repeated uploads hit the same key |
| Workers | The current pipeline without the folder watcher, one per GPU | Reuses the existing code |
| Model server | Ollama next to each worker. Compare vLLM in phase 2 | vLLM batches requests, but needs Linux and must be tested with this model |
| Interface | Streamlit until there are many concurrent users | It keeps a session per open tab, so it needs sticky routing when replicated |

### Life of a document

1. The API hashes the file and uploads it to object storage.
2. In one transaction, it inserts the document and its job. If the tenant already has that hash, it stops here.
3. A worker claims the job, downloads the file, and runs prepare, extract and validate.
4. In one transaction, it saves the result and deletes the job.

If the API stops between steps 1 and 2, a file is left without a document. A daily cleanup removes such files once they are over a day old.

## 5. Partitioning

### Choosing the key

| Key | Good | Bad | Verdict |
|---|---|---|---|
| **`tenant_id`** | Every user-facing query stays in one partition, and deleting or moving a tenant is simple | One very large tenant can overload a partition | **Use this** |
| `file_hash` | Very even spread | Every list, search and total must ask all partitions | No |
| Upload month | Easy archiving | Uniqueness of `file_hash` cannot be enforced across months | No |
| `document_date` | Fits monthly totals | Can be missing, and corrections would move rows between partitions | No |
| `status` | Small set of open work | Every document changes partition as it is processed | No |

### Layout

Hash partitioning into 16 partitions. The tables are created this way during the move to PostgreSQL, because partitioning a full table later means copying it.

```sql
-- Sketch, not yet tested.
CREATE TABLE documents (
    tenant_id  uuid   NOT NULL,
    id         bigint GENERATED ALWAYS AS IDENTITY, -- needs PostgreSQL 17 or later
    file_hash  text   NOT NULL,
    object_key text   NOT NULL,
    status     text   NOT NULL,
    -- the other columns stay as they are today
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, file_hash)
) PARTITION BY HASH (tenant_id);

CREATE TABLE documents_p00 PARTITION OF documents
    FOR VALUES WITH (MODULUS 16, REMAINDER 0);
-- repeat for remainders 1 to 15
```

- `items`, `extractions` and `corrections` also get `tenant_id` and the same 16 partitions, so joins stay inside one partition.
- **Every query must filter by `tenant_id`.** Without it, PostgreSQL searches all 16 partitions.
- Row-level security is a second barrier in case a query forgets the filter.
- Text search moves from FTS5 to a `tsvector` column with the `simple` configuration and `unaccent`, so that "paine" still finds "pâine".
- `jobs` is not partitioned. It holds only unfinished work and stays small.

### Partitions and shards

Partitions split tables inside **one** database server. They help with maintenance and index size, but add no hardware. **Shards** place tenants on different servers. Phase 4 adds them with a small directory table, `tenant_id -> server`, rather than a formula, so that one tenant can be moved without moving the others.

### Uneven tenants

- **In the queue:** limit how many jobs one tenant may have running, so a bulk import does not block everyone else.
- **In the data:** move a very large tenant to its own server through the directory table.

## 6. Reliability

### Claiming work

```sql
-- Sketch, not yet tested. A claim hides the job for two minutes.
UPDATE jobs
SET available_at = now() + interval '2 minutes', attempt = attempt + 1
WHERE id = (
    SELECT id FROM jobs
    WHERE available_at <= now()
    ORDER BY available_at
    LIMIT 1
    FOR UPDATE SKIP LOCKED
)
RETURNING id, tenant_id, document_id, attempt;
```

- While working, the worker extends `available_at` every 30 seconds. This needs a separate thread, because one model request may take up to 180 seconds.
- If a worker dies, the job becomes available again within two minutes.
- A job can therefore run twice. When saving, the worker checks that `attempt` is still its own number, and otherwise discards its result.
- The rule that a model run never replaces a human review stays.

### Failures

| Failure | Response |
|---|---|
| Worker or GPU dies | Another worker claims the job after the time limit |
| Model server unavailable | Release the job without counting the attempt, and stop claiming for 30 s |
| Bad or unreadable file | Mark as `failed` after 2 attempts, as today |
| File crashes the worker | `attempt` is counted at the claim, so it also ends as `failed` |
| Database unavailable | Uploads and saving stop. Use a standby server and tested backups |
| Queue grows too fast | Accept uploads, show the waiting time, and add workers |

### What to measure

- Age of the oldest waiting job. This is the best signal for adding workers.
- Seconds per document and GPU use, per worker
- Share of documents that are failed, sent to review, or corrected, per model and prompt version
- Size and load per partition and per tenant

## 7. Phases

Move on only when the trigger happens.

### Phase 0: fix the single PC

**Trigger:** none. Useful at any size.

- [ ] Load the Documents page in pages of 100, and filter by type and status in SQL
- [ ] Load items for all listed documents in one query
- [ ] Count the review queue in SQL instead of loading the documents
- [ ] Claim a document before processing it, so two pipelines cannot do the same work
- [ ] Store file paths relative to the data folder
- [ ] Measure accuracy and time on at least 30 real documents

**Done when:** the Documents page opens in under 200 ms with 50,000 synthetic documents.

### Phase 1: shared services, one worker

**Trigger:** a second person or a second machine needs access.

- [ ] Decide who is a tenant, and add sign-in
- [ ] Add `tenant_id` to every table and every `Storage` method
- [ ] Move to PostgreSQL with the partitions from section 5
- [ ] Move files to object storage
- [ ] Add the `jobs` table, and turn the inbox folder into a small upload agent
- [ ] Replace the file lock with a worker heartbeat in the database
- [ ] Write a migration that copies the SQLite data and compares counts and totals

**Done when:** all current features work, and tests prove that one tenant cannot read another's data.

### Phase 2: several GPU workers

**Trigger:** the oldest job regularly waits longer than users accept, for example 5 minutes.

- [ ] Run one worker per GPU, on any machine that reaches the database and storage
- [ ] Limit running jobs per tenant
- [ ] Compare Ollama and vLLM on the same documents, for both speed and accuracy
- [ ] Test by killing workers during processing

**Done when:** two workers handle at least 1.8 times the documents of one, and killing a worker loses nothing.

### Phase 3: high availability

**Trigger:** downtime starts to cost money or trust.

- [ ] Add a standby database and practise switching to it
- [ ] Send lists and totals to a read replica if the main server is busy
- [ ] Run several API and interface instances
- [ ] Add and remove workers based on the age of the oldest job

**Done when:** any one machine can fail without losing accepted uploads.

### Phase 4: shards

**Trigger:** the largest practical database server is no longer enough for writes or storage.

- [ ] Add the tenant directory and route each request through it
- [ ] Give each shard its own `jobs` table, and let workers poll all shards
- [ ] Build and rehearse moving one tenant: copy, catch up, briefly pause writes, switch
- [ ] Compare with Citus, which shards PostgreSQL by the same key

**Done when:** a tenant can be moved between servers with under a minute of paused writes.

## 8. Privacy

The app promises that nothing leaves the PC. **Phase 1 ends that promise**, even if every server is your own. Before then:

- Decide where data may live: own network only, rented servers, or a cloud provider
- Encrypt connections and stored files
- Let a tenant export and delete everything, including files, model output and backups after a set period
- Keep document contents out of logs
- Check GDPR duties before storing other people's documents

## 9. Not planned

| Idea | Reason |
|---|---|
| Kafka or RabbitMQ | At 1,000,000 documents a day the queue handles about 12 jobs a second, which PostgreSQL can manage |
| Kubernetes | A few workers can run as ordinary services. Reconsider in phase 3 |
| Elasticsearch | Searches stay within one tenant, so PostgreSQL text search should be enough |
| A service for each pipeline step | Only extraction is slow, so splitting the rest adds network calls and no speed |
| Splitting one document across workers | Documents have at most 4 image pages |

## 10. Open decisions

1. Who is a tenant: a person, a household or a company?
2. Is this for your own machines, or a service for others?
3. How many documents a day are expected, and how long may one wait?
4. How long must files and raw model output be kept?

The answers to 2 and 3 decide whether anything after phase 0 is needed.
