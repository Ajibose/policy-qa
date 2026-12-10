# Project Brief: Company Policy Q&A Assistant (RAG with citations)
Skills tested: Retrieval-Augmented Generation, embeddings, prompt design, basic evaluation, simple API.
Build a small assistant that answers employee questions using only a set of company policy documents we provide (leave, travel, remote work, expenses, and so on). Every answer must cite the document it came from. If the documents do not contain the answer, the assistant must say so instead of guessing.
Expose the assistant through a simple REST endpoint (for example POST /ask). You may use any LLM provider or a free local model. Any vector store is fine, including an in-memory one. A user interface is not required.
Finally, run the assistant on the 15 test questions we provide and report how many it answered correctly, how many it correctly refused, and where it failed.
## Deliverables
1. Git repository containing:
   - Code for a runnable POST /ask service that follows API_CONTRACT.md.
   - A README with: setup steps; models used; design choices with reasons (how documents are split, the embedding model, how many chunks are retrieved, how refusal works); summary counts of correct answers, correct refusals and failures.
   - An evaluation script and results.csv covering all 15 test questions, with failures explained in the notes column.
2. (Optional) Short write-up (1-2 pages): where the assistant failed, what you would improve, and known limitations.
3. (Optional) Demo video (2-3 minutes): starting the service and asking a few questions from the terminal.
