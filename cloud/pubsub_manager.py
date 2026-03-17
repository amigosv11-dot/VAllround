from google.cloud import pubsub_v1
import datetime
import json
import time

PROJECT_ID = "vallround"

# Инициализация клиентов
publisher = pubsub_v1.PublisherClient()
subscriber = pubsub_v1.SubscriberClient()

def publish_message(topic_id, message_dict):
    """
    Публикует сообщение в указанный топик Pub/Sub.
    """
    topic_path = publisher.topic_path(PROJECT_ID, topic_id)
    
    # Pub/Sub ожидает байтовую строку
    data = json.dumps(message_dict).encode("utf-8")
    
    try:
        future = publisher.publish(topic_path, data)
        print(f"✅ Сообщение отправлено в топик '{topic_id}'. ID: {future.result()}")
        return True
    except Exception as e:
        print(f"❌ Ошибка при отправке сообщения в Pub/Sub: {e}")
        return False

def listen_for_messages(subscription_id, timeout_seconds=10):
    """
    Слушает сообщения из подписки Pub/Sub в течение заданного времени (для тестов).
    На практике скрипт будет работать бесконечно.
    """
    subscription_path = subscriber.subscription_path(PROJECT_ID, subscription_id)

    def callback(message):
        try:
            data = json.loads(message.data.decode("utf-8"))
            print(f"\n📨 [ПОЛУЧЕНО СООБЩЕНИЕ из {subscription_id}]:")
            print(json.dumps(data, indent=2, ensure_ascii=False))
            # Сообщаем Pub/Sub, что мы обработали сообщение (удаляет его из очереди)
            message.ack()
        except Exception as e:
            print(f"Ошибка при обработке сообщения: {e}")
            message.nack()

    try:
        # Подписываемся на получение сообщений
        streaming_pull_future = subscriber.subscribe(subscription_path, callback=callback)
        print(f"🎧 Слушаем топик через '{subscription_id}' в течение {timeout_seconds} секунд...\n")
        
        # Работаем в течение таймаута
        with subscriber:
            try:
                streaming_pull_future.result(timeout=timeout_seconds)
            except TimeoutError:
                # Нормальное завершение по таймауту
                streaming_pull_future.cancel()
                streaming_pull_future.result()
    except Exception as e:
        print(f"❌ Ошибка при прослушивании Pub/Sub: {e}")

if __name__ == "__main__":
    print("--- Тестирование Pub/Sub ---")
    
    topic = "agent-handoff"
    # По умолчанию GCP обычно создает подписку <topic-id>-sub, проверим это
    # Если ты не убрал там галочку, она должна называться именно так
    sub = f"{topic}-sub" 
    
    test_msg = {
        "from": "Gemini (Тестовый скрипт)",
        "to": "Opus",
        "task": "Написать парсер",
        "timestamp": datetime.datetime.now().isoformat()
    }
    
    # 1. Отправляем сообщение
    print("Отправка сообщения...")
    publish_message(topic, test_msg)
    
    # 2. Ждем доставку
    time.sleep(2)
    
    # 3. Читаем сообщение
    print("\nЧтение сообщения...")
    listen_for_messages(sub, timeout_seconds=5)
    print("\n✅ Тест Pub/Sub завершен.")
