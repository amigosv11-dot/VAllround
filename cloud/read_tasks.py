import time
from pubsub_manager import listen_for_messages

if __name__ == "__main__":
    print("Чтение задач из Telegram (Pub/Sub: tasks-new-sub)...")
    listen_for_messages("tasks-new-sub", timeout_seconds=10)
    print("Завершено.")
