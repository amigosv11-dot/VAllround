import os

def search_files(directory, search_str):
    for root, dirs, files in os.walk(directory):
        for file in files:
            if file.endswith(('.py', '.md', '.txt')):
                path = os.path.join(root, file)
                try:
                    with open(path, 'r', encoding='utf-8') as f:
                        if search_str in f.read():
                            print(f"Found in: {path}")
                except:
                    try:
                        with open(path, 'r', encoding='latin-1') as f:
                            if search_str in f.read():
                                print(f"Found in: {path}")
                    except:
                        pass

if __name__ == "__main__":
    search_files(".", "Охотник")
