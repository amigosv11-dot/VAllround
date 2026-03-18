#!/usr/bin/env python3
"""
julie_vm_bench.py — Тест мощности и скорости ВМ агента Julie
============================================================
Автор: Opus (Antigravity)
Дата: 2026-03-19

Замеряет:
  - CPU (операции в секунду)
  - RAM (скорость чтения/записи)
  - Disk (I/O скорость)
  - Network (Ping до Google API)
"""

import time
import os
import platform
import multiprocessing
import sys

def cpu_bench(duration=5):
    print(f"--- CPU Benchmark ({duration}s) ---")
    start = time.time()
    count = 0
    while time.time() - start < duration:
        _ = 1234567 * 7654321
        count += 1
    ops_per_sec = count / duration
    print(f"Результат: {ops_per_sec:,.0f} операций/сек")
    return ops_per_sec

def ram_bench(size_mb=100):
    print(f"--- RAM Benchmark ({size_mb} MB) ---")
    data = bytearray(size_mb * 1024 * 1024)
    start = time.time()
    for i in range(len(data)):
        data[i] = i % 256
    end = time.time()
    speed = size_mb / (end - start)
    print(f"Результат: {speed:.2f} MB/s")
    return speed

def disk_bench():
    print("--- Disk I/O Benchmark ---")
    test_file = "test_io.tmp"
    size_mb = 50
    start = time.time()
    with open(test_file, "wb") as f:
        f.write(os.urandom(size_mb * 1024 * 1024))
    write_time = time.time() - start
    
    start = time.time()
    with open(test_file, "rb") as f:
        _ = f.read()
    read_time = time.time() - start
    
    os.remove(test_file)
    print(f"Write: {size_mb/write_time:.2f} MB/s | Read: {size_mb/read_time:.2f} MB/s")
    return size_mb/write_time, size_mb/read_time

def network_bench():
    print("--- Network Latency ---")
    try:
        import requests
        start = time.time()
        requests.get("https://generativelanguage.googleapis.com", timeout=5)
        latency = (time.time() - start) * 1000
        print(f"Latency to Gemini API: {latency:.0f}ms")
        return latency
    except:
        print("Network test failed.")
        return None

if __name__ == "__main__":
    print(f"VM OS: {platform.system()} {platform.release()}")
    print(f"CPU Cores: {multiprocessing.cpu_count()}")
    print("-" * 30)
    
    cpu_ops = cpu_bench()
    ram_speed = ram_bench()
    d_write, d_read = disk_bench()
    lat = network_bench()
    
    print("\n" + "="*30)
    print("ИТОГОВЫЙ ОТЧЕТ Julie VM")
    print(f"CPU: {cpu_ops:,.0f} ops/s")
    print(f"RAM: {ram_speed:.2f} MB/s")
    print(f"DISK: W {d_write:.1f} / R {d_read:.1f} MB/s")
    print(f"NET: {lat:.0f}ms" if lat else "NET: N/A")
    print("="*30)
