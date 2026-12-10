# Design

This document records the design decisions behind the Company Policy Q&A Assistant: the context, the options considered, what was chosen and why, and the consequences. It grows step by step; each pull request adds the decisions it implements.

## Constraints that shape every decision

- Graders run the service on their own machine, with their own API keys, and test it with their own script against `docs/API_CONTRACT.md`.
- Every citation quote is checked automatically, word for word, against the source file.
- A submission is not graded if it cannot be started from the README, or if any secret appears in the repository or its Git history.
- The build has a two-day budget.

## Decisions

### D1. `doc_id` is the policy file name without `.md`
Required by the API contract.

### D2. A production-style RAG pipeline, despite the small corpus
- Context: 10 documents, about 2,000 words. The whole corpus would fit in a single prompt.
- Options: send every document with every question; or retrieve only the relevant chunks.
- Decision: a full retrieval pipeline.
- Why: the brief tests retrieval-augmented generation, and a real policy library grows to hundreds of documents. The design must keep working at that size.

### D3. Structure-first chunking with safety nets
- Context: all policies follow one Markdown template (`## N. Title` sections), and the contract cites the top-level section number.
- Options: fixed-size chunks; one chunk per section; structure-first with safety nets.
- Decision: one chunk per top-level section. Sections longer than a word limit are split at sentence boundaries and keep their section number. Documents without `##` sections fall back to size-based splitting. Each chunk's search text is prefixed with the document title, policy code and section heading.
- Why: the chunk matches the citation unit; each chunk holds one topic, so embeddings stay sharp; and headings carry meaning. "Domestic travel: NGN 30,000 per day" only makes sense under "5. Per diem", because section 2 of the same policy also starts with "Domestic travel".
- Consequences: documents that do not follow the template are handled less precisely (see D18).

### D4 and D15. Chunking is measured, not assumed
- Decision: three configurations are compared on retrieval: structure-first with the prefix, structure-first without the prefix, and size-based windows (about 120 words, 20-word overlap). The size-based splitter is the same code as D3's fallback; as a baseline it exists for evaluation only.
- Why: chunking is the most important design choice, so it is backed by numbers.
- Notes: the baseline cuts at sentence boundaries, which is kinder than naive word-count splitting; it is reported as "size-based (sentence-aware)". It was time-boxed: had it cost more than about 45 minutes, only the prefix comparison would have been kept.

### D5. Local development on WSL, Docker-ready from day one
Docker is added before submission as a second way to run the service. Until then, every setting comes from environment variables, the server binds 0.0.0.0, and no paths are absolute.

### D6. uv for Python, dependencies and the lockfile
`uv.lock` makes installs reproducible locally, in CI and later in Docker.

### D7. Git workflow
A public repository. Each step is built on its own branch and squash-merged through a pull request after review. Branches starting with `exp/` are used for throwaway experiments. Anything compared in the README lives on main behind a setting, so the comparison can be re-run.

### D8. Generation: Gemini first, Anthropic only when Gemini fails
- Context: graders use their own keys; free tiers rate-limit; under the contract a rate-limit error must become a 500, which counts as a failed request.
- Decision: Gemini is the primary model. Anthropic Claude is used only when Gemini fails at the provider level: rate limits (429), server errors (5xx), timeouts and connection errors. No OpenAI support, because it is not tested.
- Principle: the fallback exists for availability, not quality. A bad answer is fixed in the system (prompt, validation, evaluation), never by switching models.
- The evaluation runs with the fallback disabled, so `results.csv` reflects one model.
- Still open: whether the Anthropic key is required or recommended; how the 60-second budget is split; the exact fallback chain; whether invalid JSON counts as a bad answer.

### D9. Embeddings: one local model
- Decision: `BAAI/bge-small-en-v1.5` through fastembed (ONNX, no PyTorch), pinned, and measured against `BAAI/bge-base-en-v1.5`.
- Why: least likely to fail. There is no network call per question, no rate limit, no outage and no silent model update, and retrieval keeps working whichever LLM is answering. No extra key is needed.
- Note: different embedding models do not share a vector space. Questions and documents are always embedded with the same model, the index records which model built it (D14), and any similarity threshold is specific to the model.

### D10. Hybrid retrieval followed by a reranker
- Keyword search (BM25) catches exact tokens such as amounts, policy codes and internal terms ("per diem", "TOIL", "PeopleHub").
- Embeddings catch paraphrases ("I lost my laptop" vs "Loss or theft").
- The two rankings are merged by rank (Reciprocal Rank Fusion), because their scores are on unrelated scales.
- A cross-encoder reranker then reads the question and each candidate together. The corpus is full of same-topic decoys: travel section 1 "Approval" vs expense section 3 "Approvals"; the 30-day claim deadline vs the 20th-of-the-month payroll cut-off; leave carry-over vs leave paid out on leaving.
- Two rerankers are measured; the pair is to be confirmed. The reranker can be switched off by a setting.
- Known risk: for multi-part questions, a section that answers only one part can be ranked down. The measurement will show whether this happens.

### D11. Vector store: Qdrant in local mode
Embedded in the application, so graders do not run a separate server.

### D12. Keyword search lives in our own code
Our code builds the BM25 index and merges it with the Qdrant results. This gives full control over tokenisation (for example, "80,000" matching "80000") and makes it easy to see why a chunk was found.

### D13. Embeddings are stored on disk
- Startup loads saved embeddings instead of recomputing them.
- Consequence: Qdrant local mode locks its folder to one process, so the service runs as a single worker. This is listed as a known limitation.

### D14. The index fingerprint is part of the collection name
- A hash of the policy files, the embedding model and its version, the query/document prefix setting and the chunking settings becomes part of the Qdrant collection name.
- If any of them changes, a new collection is built first and the old one is deleted afterwards, so a stale or mismatched index is never loaded.
- The BM25 index is rebuilt in memory at every startup and always matches.

### D16. Cross-references are followed one hop
- Context: some sections point to another policy instead of stating the rule. For example, travel section 6 says taxi costs "are claimed under the Expense Reimbursement Policy (FIN-01)".
- Decision: the parser reads each document's policy code from its header and records references, either by code or by an exact policy title, as links. At search time, when a retrieved chunk links to another policy, the best-matching sections of that policy are also retrieved: one hop only, a few chunks at most. The reranker filters out linked sections that are not relevant.

### D17. The header line is citable as section "0"
- Context: each policy's header line (policy code, version, effective date, owner) sits outside any numbered section.
- Decision: the header becomes its own chunk with section "0". It can be switched off with the setting `CITE_HEADER`.
- Why: questions such as "When did the remote work policy take effect?" are answered from the documents instead of being refused. The quote is exact text from the file.
- Risk: a strict checker that expects only `## N.` section numbers may reject "0". The README documents what "0" means.

### D18. Section values for documents that do not follow the template
- A numbered heading (`## 4. Title`) gives "4".
- An unnumbered heading (`## Title`) gives the heading text.
- No headings at all gives "" (empty), so nothing is invented.
- Sub-headings (`###`) roll up into their top-level section, as the contract asks for the top-level number.
- Only `.md` files are read.

## Schedule and cut list

- Day 1: parser and chunking; retrieval and its measurements; generation, refusal and citations.
- Day 2: the API to the contract; evaluation and `results.csv`; README, Docker, write-up and demo.
- Never cut: the contract-exact API, no secrets in the repository, the README contents the brief requires, the evaluation script and an honest `results.csv`.
- Cut first, in this order, if time runs short: the second embedding model comparison; extra test questions beyond the official 15; the demo video; the write-up (folded into the README); Docker.

## Known limitations so far

- The service runs as a single process (D13).
- Only `.md` policy files are read (D18).
- Documents without `##` sections use the size-based fallback, so their citations have an empty section (D18).
- Section "0" may not match a checker that expects only `## N.` numbers (D17).

## Open decisions

- How citation quotes are produced (Step 3).
- LLM details: required or recommended Anthropic key, time budget split, fallback chain, invalid JSON (D8).
- Which two rerankers are compared (D10).
- How many chunks go to the reranker and to the LLM (decided by measurement in Step 2).
