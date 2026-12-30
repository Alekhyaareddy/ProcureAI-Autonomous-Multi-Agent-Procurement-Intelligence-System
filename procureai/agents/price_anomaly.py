"""Isolation Forest screening of quotation prices; labels are never model features."""
from __future__ import annotations
import sqlite3
import json
from datetime import datetime, timezone
from hashlib import sha256
from uuid import uuid4
from pathlib import Path

import joblib
import sklearn
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.metrics import precision_score, recall_score, f1_score

def persist_findings(db, result, *, workflow_id=None, screening_id=None):
    """Persist scored findings with their provenance in the caller's transaction."""
    now = datetime.now(timezone.utc).isoformat()
    for finding in result.get("findings", []):
        line_id = finding["quote_line_id"]
        provenance = db.execute(
            "SELECT q.quote_id, q.supplier_id, s.name AS supplier_name, ql.sku "
            "FROM quote_lines ql JOIN quotes q USING(quote_id) JOIN suppliers s USING(supplier_id) "
            "WHERE ql.quote_line_id=?", (line_id,)).fetchone()
        if provenance is None:
            raise ValueError("Screened quotation line no longer exists")
        details = {**finding, **dict(provenance), "requisition_id": result.get("requisition_id"),
                   "screened_count": result.get("screened_count"), "training_count": result.get("training_count"),
                   "workflow_id": workflow_id, "screening_id": screening_id}
        result_id = (sha256(f"{screening_id}:{line_id}".encode()).hexdigest()
                     if screening_id else str(uuid4()))
        db.execute("INSERT INTO anomaly_results VALUES (?,?,?,?,?,?,?,?) "
                   "ON CONFLICT(anomaly_result_id) DO NOTHING",
                   (result_id, line_id, result["model_version"], finding["anomaly_score"],
                    int(finding["is_anomaly"]), finding["severity"], json.dumps(details), now))


class PriceAnomalyAgent:
    name="price_anomaly"
    def __init__(self,database:Path,contamination:float=0.05,random_state:int=2026):
        if not 0.0 < contamination < 0.5: raise ValueError("contamination must be between 0 and 0.5")
        self.database=Path(database); self.contamination=contamination; self.random_state=random_state
    def _model(self, matrix):
        signature = sha256(matrix.tobytes() + repr((
            matrix.shape, self.contamination, self.random_state, sklearn.__version__, "v1"
        )).encode()).hexdigest()
        directory = self.database.parent / "anomaly_models"
        artifact = directory / "isolation-forest.joblib"
        try:
            saved = joblib.load(artifact)
            if saved["signature"] == signature:
                return saved["model"], saved["trained_at"]
        except (OSError, ValueError, TypeError, KeyError, EOFError):
            pass
        model = IsolationForest(n_estimators=150, contamination=self.contamination,
                                random_state=self.random_state).fit(matrix)
        trained_at = datetime.now(timezone.utc).isoformat()
        temporary = directory / f"{uuid4()}.tmp"
        try:
            directory.mkdir(parents=True, exist_ok=True)
            joblib.dump({"signature": signature, "model": model, "trained_at": trained_at}, temporary)
            temporary.replace(artifact)
        except OSError:
            temporary.unlink(missing_ok=True)
        return model, trained_at

    def execute(self,requisition_id:str):
        c=sqlite3.connect(f"file:{self.database.resolve().as_posix()}?mode=ro",uri=True); c.row_factory=sqlite3.Row
        try:
            rows=c.execute("SELECT q.requisition_id,q.quote_date, ql.quote_line_id, ql.sku, ql.unit_price_paise, ql.quantity, ql.tax_rate_basis_points, ql.shipping_paise FROM quotes q JOIN quote_lines ql USING(quote_id) WHERE q.currency='INR' ORDER BY q.quote_date,ql.quote_line_id").fetchall()
            if len(rows)<5:return {"requisition_id":requisition_id,"model_version":"isolation-forest-v1","findings":[],"screened_count":0,"training_count":len(rows),"human_review_required":True,"warnings":["Fewer than five training observations"]}
            sku_medians={}
            for r in rows: sku_medians.setdefault(r["sku"],[]).append(r["unit_price_paise"])
            features=[]
            for r in rows:
                median=float(np.median(sku_medians[r["sku"]])) or 1.0
                feature=[float(np.log1p(r["unit_price_paise"]/median)),float(r["tax_rate_basis_points"])/10000.0,float(r["shipping_paise"])/(r["unit_price_paise"]*max(1,r["quantity"]) or 1)]
                features.append(feature)
            # Fit for exploratory screening. Ground truth is stored separately.
            matrix = np.asarray(features, dtype=float)
            model, trained_at = self._model(matrix)
            target_ids = [i for i, row in enumerate(rows) if row["requisition_id"] == requisition_id]
            if not target_ids:
                return {"requisition_id": requisition_id, "model_version": "isolation-forest-v1",
                        "findings": [], "screened_count": 0, "training_count": len(rows), "trained_at": trained_at, "human_review_required": False,
                        "warnings": ["No comparable quote lines for this requisition",
                                     "Ground-truth labels are excluded from model inputs"]}
            pred=model.predict(matrix[target_ids]); scores=-model.score_samples(matrix[target_ids])
            findings=[]
            for ix,p,s in zip(target_ids,pred,scores):
                if p<0:
                    r=rows[ix]; findings.append({"quote_line_id":r["quote_line_id"],"anomaly_score":float(s),"is_anomaly":True,"severity":"high" if s>0.7 else "medium","explanation":"SKU-relative price, tax rate or shipping ratio is unusual in the comparison data. Review the source quote.","features":{"log_relative_unit_price":float(matrix[ix,0]),"tax_rate":float(matrix[ix,1]),"shipping_ratio":float(matrix[ix,2])}})
            return {"requisition_id":requisition_id,"model_version":"isolation-forest-v1","findings":findings,"screened_count":len(target_ids),"training_count":len(rows),"trained_at":trained_at,"human_review_required":bool(findings),"warnings":["ML flags are review signals; deterministic business-rule violations are evaluated separately","Ground-truth labels are excluded from model inputs"]}
        finally:c.close()

    def evaluate_temporal_holdout(self):
        """Evaluate labeled samples chronologically; ground truth is joined only after prediction."""
        c=sqlite3.connect(f"file:{self.database.resolve().as_posix()}?mode=ro",uri=True); c.row_factory=sqlite3.Row
        try:
            rows=c.execute("SELECT e.sample_id,e.sample_date,e.features_json,g.true_label FROM anomaly_evaluation_samples e LEFT JOIN anomaly_ground_truth g USING(sample_id) ORDER BY e.sample_date,e.sample_id").fetchall()
            labeled=[r for r in rows if r["true_label"] is not None]
            if len(labeled)<10:return {"status":"insufficient_labeled_samples","sample_count":len(labeled),"metrics":None,"split":"chronological 80/20 holdout","note":"No metrics are reported until at least ten labeled samples are available."}
            split=max(1,int(len(labeled)*0.8)); train=labeled[:split]; test=labeled[split:]
            if not test or len({r["true_label"] for r in test})<2:return {"status":"insufficient_test_classes","sample_count":len(labeled),"metrics":None,"split_date":test[0]["sample_date"] if test else None,"note":"Chronological holdout must contain both classes before reporting metrics."}
            xtrain=np.asarray([json.loads(r["features_json"]) for r in train],dtype=float); xtest=np.asarray([json.loads(r["features_json"]) for r in test],dtype=float)
            model=IsolationForest(n_estimators=150,contamination=self.contamination,random_state=self.random_state).fit(xtrain)
            predicted=(model.predict(xtest)<0).astype(int); truth=np.asarray([r["true_label"] for r in test],dtype=int)
            return {"status":"evaluated","sample_count":len(labeled),"train_count":len(train),"test_count":len(test),"split_date":test[0]["sample_date"],"metrics":{"precision":float(precision_score(truth,predicted,zero_division=0)),"recall":float(recall_score(truth,predicted,zero_division=0)),"f1":float(f1_score(truth,predicted,zero_division=0))},"split":"chronological 80/20 holdout","labels_used_only_for_holdout_scoring":True}
        finally:c.close()
