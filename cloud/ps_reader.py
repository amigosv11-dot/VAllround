from google.cloud import pubsub_v1
import json
import os

def read_queue():
    project_id = "vallround"
    # Попробуем стандартные имена подписок
    subs = ["tasks-new-sub", "tasks-new", "alerts-sub"]
    subscriber = pubsub_v1.SubscriberClient()
    
    print("--- ОЧЕРЕДЬ СООБЩЕНИЙ ---")
    for sub_id in subs:
        sub_path = subscriber.subscription_path(project_id, sub_id)
        try:
            # Тянем сообщения без подтверждения (ack), просто чтобы прочитать
            response = subscriber.pull(request={"subscription": sub_path, "max_messages": 10}, timeout=5)
            for msg in response.received_messages:
                data = msg.message.data.decode("utf-8")
                print(f"[{sub_id}] {data}")
        except:
            continue
    print("------------------------")

if __name__ == "__main__":
    read_queue()
