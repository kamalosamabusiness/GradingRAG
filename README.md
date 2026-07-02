### **Setup Process:**

**1. Open the Folder: Open the JIC\_Grading\_App folder on the Desktop.**



**2. Open Terminal: Click the address bar at the very top of the folder window, delete whatever is there, type cmd, and hit Enter. (This opens a black terminal window locked right to that folder).**



**3. Build the App: Type this command and hit Enter:**

**Code:**

docker-compose up -d --build

*(Wait a minute or two for it to finish setting everything up).*



**4. Download the AI Brain: Because Docker creates a fresh, isolated environment, it needs to download the Qwen AI brain once. Run this command:**

**Code:**

docker exec -it ollama\_backend ollama run qwen2.5:7b

*(Let it download to 100%. Once it says "success", type /bye and hit Enter).*



**5. Run (http://localhost:8501) in Chrome**



*TO DELETE THE APP RUN (docker-compose down rmi all -v)*

