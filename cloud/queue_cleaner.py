from google.cloud import pubsub_v1
import json
import os

def process():
    project_id = "vallround"
    subscriber = pubsub_v1.SubscriberClient()
    sub_path = subscriber.subscription_path(project_id, "tasks-new-sub")
    
    print("--- НОВЫЕ ЗАДАЧИ ИЗ ОБЛАКА ---")
    try:
        response = subscriber.pull(request={"subscription": sub_path, "max_messages": 20}, timeout=5)
        for msg in response.received_messages:
            data = json.loads(msg.message.data.decode("utf-8"))
            print(f"От: {data.get('from')} | Кому: {data.get('to')} | Суть: {data.get('task')}")
            # Подтверждаем получение, чтобы они не висели
            subscriber.acknowledge(request={"subscription": sub_path, "ack_ids": [msg.ack_id]})
    except Exception as e:
        print(f"Очередь пуста или ошибка: {e}")
    print("-----------------------------")

if __name__ == "__main__":
    process()
