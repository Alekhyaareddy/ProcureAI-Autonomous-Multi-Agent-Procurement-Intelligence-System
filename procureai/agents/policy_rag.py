"""Policy retrieval over structured SQLite policy rules using ChromaDB embeddings."""
from __future__ import annotations
import hashlib, json, re, sqlite3
from pathlib import Path
import chromadb
from sklearn.feature_extraction.text import HashingVectorizer
from procureai.config import settings
from procureai.llm.factory import get_provider
from procureai.agents.policy_answers import amount_paise, explain, topics
from procureai.llm.provider import ProviderUnavailable

class PolicyRAGAgent:
    name="policy_rag"
    def __init__(self,database:Path,chroma_path:Path|None=None,provider=None,client=None):
        self.database=Path(database); self.client=client or chromadb.PersistentClient(path=str(chroma_path or settings.chroma_path)); self.provider=provider; self.embedder=None; self.vectorizer=HashingVectorizer(n_features=384,alternate_sign=False,norm="l2")
        model_root=Path(settings.model_path)
        model_dir=model_root if (model_root/"modules.json").is_file() else model_root/settings.embedding_model.replace("/","--")
        try:
            if model_dir.is_dir():
                from sentence_transformers import SentenceTransformer
                self.embedder=SentenceTransformer(str(model_dir),local_files_only=True,trust_remote_code=False)
        except Exception:
            self.embedder=None
        self.embedding_backend="sentence-transformers" if self.embedder else "sklearn-hashing-fallback"
    def _embed(self,texts):
        if self.embedder is not None:return self.embedder.encode(texts,normalize_embeddings=True).tolist()
        return self.vectorizer.transform(texts).toarray().tolist()
    def index(self):
        c=sqlite3.connect(f"file:{self.database.resolve().as_posix()}?mode=ro",uri=True)
        try: rows=c.execute("SELECT rule_id,rule_type,condition_json,threshold_json,action_json,description,effective_from FROM policy_rules ORDER BY rule_id").fetchall()
        finally:c.close()
        self.rules = {row[0]: row for row in rows}
        revision = hashlib.sha256(json.dumps(
            [self.embedding_backend, settings.embedding_model, rows]
        ).encode()).hexdigest()[:24]
        self.collection = self.client.get_or_create_collection(
            f"procurement_policy_{revision}", metadata={"hnsw:space": "cosine"})
        if self.collection.count() == len(rows):
            return len(rows)
        ids=[]; docs=[]; metas=[]
        for r in rows:
            rid,typ,condition,threshold,action,description,effective=r; ids.append(rid)
            docs.append(f"{rid}. {description} Rule type: {typ}. Condition: {condition}. Threshold: {threshold}. Action: {action}. Effective from: {effective}.")
            metas.append({"rule_id":rid,"rule_type":typ,"effective_from":effective})
        if ids:
            for start in range(0,len(ids),100):
                ix=slice(start,start+100); self.collection.upsert(ids=ids[ix],documents=docs[ix],metadatas=metas[ix],embeddings=self._embed(docs[ix]))
        return len(ids)
    def execute(self, question: str, history: list[str] | None = None):
        question = question.strip()
        if not question:
            raise ValueError("Question is required")
        result = {"question": question, "sources": [], "confidence": 0,
                  "insufficient_context": False, "provider": "none", "provider_fallback": False,
                  "embedding_backend": self.embedding_backend, "tables": []}
        if re.fullmatch(r"(?:hi|hello|hey|good morning|good afternoon|good evening)[!.,\s]*", question, re.I):
            return {**result, "answer": "Hi! I can help you check approval thresholds, quotation requirements, or supplier eligibility. What would you like to know?"}
        selected = topics(question)
        followup = re.match(r"^(?:and\b|what about\b|how about\b|why\b|what if (?:it|that)\b)", question, re.I)
        previous = next((turn for turn in reversed(history or []) if topics(turn)), "")
        amount = amount_paise(question)
        if previous and followup:
            selected = selected or topics(previous)
            amount = amount if amount is not None else amount_paise(previous)
        if not selected or not self.index():
            return {**result, "answer": "I do not have enough policy evidence to answer that. Try specifying the approval, quotation, currency, or supplier rule you want to check.",
                    "insufficient_context": True}
        query = question + " " + " ".join(kind.replace("_", " ") for kind in selected)
        res = self.collection.query(query_embeddings=self._embed([query])[0],
                                    n_results=min(20, self.collection.count()),
                                    include=["metadatas", "distances"])
        matches = {}
        for meta, distance in sorted(zip(res["metadatas"][0], res["distances"][0]),
                                     key=lambda pair: (round(float(pair[1]), 6), pair[0]["rule_id"])):
            if meta["rule_type"] in selected:
                matches.setdefault(meta["rule_type"], (meta["rule_id"], float(distance)))
        sections = []
        for kind in selected:
            if kind not in matches:
                continue
            rule_id, distance = matches[kind]
            _, _, _, threshold, action, description, effective = self.rules[rule_id]
            try:
                answer, rule, interpretation, table = explain(kind, json.loads(threshold), json.loads(action), amount, question)
            except (KeyError, ValueError, TypeError, StopIteration):
                continue
            sections.append(f"{answer} [{rule_id}]")
            sections.append(f"Explicit rule: {rule}")
            if interpretation:
                sections.append(f"Application to your question: {interpretation}")
            result["sources"].append({"rule_id": rule_id, "effective_from": effective,
                                      "text": f"{description} {rule}", "distance": round(distance, 6)})
            if table:
                result["tables"].append({**table, "rule_id": rule_id})
        if len(result["sources"]) < len(selected):
            result["insufficient_context"] = True
            sections.append("The retrieved policy records do not provide enough evidence to answer every part of this question.")
        result["confidence"] = max((max(0, min(1, 1 - source["distance"])) for source in result["sources"]), default=0)
        result["answer"] = "\n\n".join(sections)
        # Use deterministic rendering as the authoritative policy answer in both modes.
        # The provider remains available through the existing abstraction without sending rule JSON.
        try:
            provider = self.provider or get_provider()
            result["provider"] = provider.name
            if provider.name == "gemini" and result["sources"]:
                intro = provider.generate_text(
                    "Choose exactly one of these opening sentences for the supplied answer: "
                    "'Here is what the policy requires.' or 'Here is how the policy applies.'\n"
                    "ANSWER: " + result["answer"]
                ).strip().strip('"')
                if intro in {"Here is what the policy requires.", "Here is how the policy applies."}:
                    result["answer"] = intro + "\n\n" + result["answer"]
        except ProviderUnavailable:
            result.update(provider="mock", provider_fallback=True)
        return result
