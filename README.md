# System Monitoring Tool (Vortex Studio)

A desktop system monitoring dashboard built with Python, CustomTkinter, and psutil to display real-time CPU, RAM, GPU, temperature sensors, process management, and hardware specifications.

## Features

- **Overview:** CPU load and clock speed, RAM usage, GPU/VRAM status, disk usage, network speed, and temperature sensors in a single view.
- **Temperature Monitoring:** Reads CPU and GPU temperatures in the background and triggers alerts when thresholds are exceeded.
- **Live Graphs:** Real-time history charts for CPU, RAM, temperature, and GPU metrics.
- **Cores & Process Management:** Monitor logical core loads, filter running processes, and terminate tasks by PID.
- **Hardware Specs:** Operating system, motherboard, BIOS, CPU, RAM modules, and storage drive details.
- **Gaming Mode & Mini HUD:** Faster polling with Gaming Mode plus a compact, always-on-top live HUD window.

## Installation

Install the required dependencies using your terminal or command prompt:

```bash
pip install customtkinter psutil GPUtil pillow
