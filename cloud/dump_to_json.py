from google.cloud import firestore
import json
import os

PROJECT_ID = "vallround"
db = firestore.Client(project=PROJECT_ID)

def default_serializer(obj):
    if hasattr(obj, 'isoformat'):
        return obj.isoformat()
    raise TypeError(f"Type {type(obj)} not serializable")

def dump_all():
    data = {}
    # Read state/active_tasks
    tasks_doc = db.collection("state").document("active_tasks").get()
    if tasks_doc.exists:
        data["active_tasks"] = tasks_doc.to_dict()
    
    # Read state/current_status
    status_doc = db.collection("state").document("current_status").get()
    if status_doc.exists:
        data["current_status"] = status_doc.to_dict()
    
    # Read memory/rules
    rules_doc = db.collection("memory").document("rules").get()
    if rules_doc.exists:
        data["rules"] = rules_doc.to_dict()

    with open("cloud_dump.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=default_serializer)
    print("Dumped to cloud_dump.json")

if __name__ == "__main__":
    dump_all()
