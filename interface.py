import base64
import importlib.util
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import ttk, filedialog, messagebox

import requests

#folder where this file is, used to find tax-notifier.py and to save the dates
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
#file where the due dates are saved, so the user doesnt have to type them every day
DATES_FILE = os.path.join(BASE_DIR, "datas_ipva.json")
#file where the myzap folder is saved, so the user only has to choose it once
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
#everything the myzap server prints goes here, useful to find out why it didnt start
SERVER_LOG = os.path.join(BASE_DIR, "myzap.log")
#node.js and myzap that the windows installer puts next to this file
BUNDLED_NPM = os.path.join(BASE_DIR, "node", "npm.cmd")
BUNDLED_MYZAP = os.path.join(BASE_DIR, "myzap")
#places where node.js is usually installed, used when the program is opened by double click and the PATH is incomplete
NPM_PLACES = [r"C:\Program Files\nodejs\npm.cmd", r"C:\Program Files (x86)\nodejs\npm.cmd",
              "/usr/local/bin/npm", "/opt/homebrew/bin/npm"]

#client colors
GREEN = "#1E8449"
GREEN_DARK = "#145A32"
GREEN_LIGHT = "#E9F7EF"
WHITE = "#FFFFFF"
TEXT = "#1C2833"
ERROR = "#F5B7B1"


def load_module(name, file_name):
    #the file names have a hyphen, so they cant be imported with a normal import
    spec = importlib.util.spec_from_file_location(name, os.path.join(BASE_DIR, file_name))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


notifier = load_module("tax_notifier", "tax-notifier.py")
treatment = load_module("data_treatment", "data-treatment.py")


class QueueWriter:
    #sends everything the notifier prints to the interface log instead of the terminal
    def __init__(self, q):
        self.q = q

    def write(self, text):
        if text:
            self.q.put(("log", text))

    def flush(self):
        pass


class App:
    def __init__(self, root):
        self.root = root
        self.queue = queue.Queue()
        self.running = False
        #the myzap server started by the interface, so it can be closed together with the window
        self.server_process = None
        self.server_log = None
        self.server_starting = False
        self.config = self.load_config()

        root.title("Notificador de IPVA")
        root.configure(bg=WHITE)
        root.minsize(860, 560)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.setup_style()
        self.build_header()

        #the first screen connects whatsapp, the main screen only opens after that
        self.show_session_screen()

        self.root.after(100, self.poll_queue)

    #---------- session screen (qr code) ----------

    def show_session_screen(self):
        self.qr_image = None
        self.qr_loading = False
        self.qr_refresh_job = None

        self.session_frame = tk.Frame(self.root, bg=WHITE)
        self.session_frame.pack(fill="both", expand=True, padx=20, pady=16)

        tk.Label(self.session_frame, text="Conectar o WhatsApp", bg=WHITE, fg=GREEN_DARK,
                 font=("Segoe UI", 14, "bold")).pack(pady=(10, 4))
        #warning that stays until a new session is created, also when the program is opened again
        info = self.config.get("last_disconnect")
        if info:
            tk.Label(self.session_frame, bg=ERROR, fg=TEXT, wraplength=760, justify="left",
                     font=("Segoe UI", 10, "bold"), padx=12, pady=8,
                     text=f"O último envio parou em {info['when']} porque o WhatsApp desconectou. "
                          f"A sessão \"{info['session']}\" foi excluída e não pode ser usada de novo: "
                          "digite um novo nome de sessão e gere um novo QR Code."
                     ).pack(fill="x", pady=(0, 8))
        tk.Label(self.session_frame,
                 text="1. Clique em \"Iniciar servidor\" e aguarde.\n"
                      "2. Clique em \"Gerar QR Code\" e aguarde.\n"
                      "3. No celular: WhatsApp > Aparelhos conectados > Conectar aparelho.\n"
                      "4. Depois de escanear, clique em \"Continuar\".",
                 bg=WHITE, fg=TEXT, justify="left", font=("Segoe UI", 10)).pack(pady=(0, 10))

        #session settings, they are inputs because a new session has to be created if whatsapp bans or disconnects the number
        fields = tk.Frame(self.session_frame, bg=WHITE)
        fields.pack(pady=(0, 10))
        self.session_vars = {}
        #there is no session key field: myzap 2.0 replaces the session name with the session key on /start and /sendText,
        #but getQrCode uses the name, so they only work when both are the same value
        labels = [("api_token", "Token da API"), ("session", "Nome da sessão"), ("admin", "Número do administrador")]
        for col, (key, text) in enumerate(labels):
            tk.Label(fields, text=text, bg=WHITE, fg=GREEN_DARK,
                     font=("Segoe UI", 9, "bold")).grid(row=0, column=col, sticky="w", padx=6)
            var = tk.StringVar(value=self.config.get(key, ""))
            tk.Entry(fields, textvariable=var, width=20, relief="flat", bg=WHITE, fg=TEXT,
                     highlightthickness=1, highlightbackground=GREEN,
                     highlightcolor=GREEN_DARK).grid(row=1, column=col, padx=6, ipady=4)
            self.session_vars[key] = var
        tk.Label(fields, text="O relatório de cada envio vai para o número do administrador (com DDI e DDD, só números, ex.: 5524999999999).",
                 bg=WHITE, fg=TEXT, font=("Segoe UI", 8)).grid(row=2, column=0, columnspan=len(labels), sticky="w", padx=6, pady=(4, 0))
        #the token is the TOKEN written in the myzap .env file, so it is filled from there if it wasnt saved yet
        if not self.session_vars["api_token"].get():
            self.session_vars["api_token"].set(self.read_myzap_token())

        #white box with a green border where the qr code appears
        box = tk.Frame(self.session_frame, bg=GREEN, padx=1, pady=1)
        box.pack()
        self.qr_label = tk.Label(box, bg=WHITE, fg=TEXT, width=40, height=14,
                                 text="O QR Code vai aparecer aqui.", font=("Segoe UI", 10))
        self.qr_label.pack()

        self.session_status = tk.StringVar(value="")
        tk.Label(self.session_frame, textvariable=self.session_status, bg=WHITE, fg=GREEN_DARK,
                 font=("Segoe UI", 9), wraplength=600).pack(pady=(8, 10))

        buttons = tk.Frame(self.session_frame, bg=WHITE)
        buttons.pack()
        self.server_button = ttk.Button(buttons, text="Iniciar servidor", style="Green.TButton",
                                        command=self.start_server)
        self.server_button.pack(side="left", padx=6)
        self.qr_button = ttk.Button(buttons, text="Gerar QR Code", style="Green.TButton",
                                    command=self.generate_qr)
        self.qr_button.pack(side="left", padx=6)
        ttk.Button(buttons, text="Continuar", style="Outline.TButton",
                   command=self.continue_to_main).pack(side="left", padx=6)

        #shows which myzap folder is used, with a button to change it
        folder_row = tk.Frame(self.session_frame, bg=WHITE)
        folder_row.pack(pady=(14, 0))
        self.folder_var = tk.StringVar(value="Pasta do MyZap: " + self.config.get("myzap_folder", "não escolhida"))
        tk.Label(folder_row, textvariable=self.folder_var, bg=WHITE, fg=TEXT,
                 font=("Segoe UI", 9)).pack(side="left")
        ttk.Button(folder_row, text="Alterar pasta", style="Outline.TButton",
                   command=self.choose_myzap_folder).pack(side="left", padx=(8, 0))

    #---------- myzap server ----------

    def load_config(self):
        config = {}
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, encoding="utf-8") as f:
                    config = json.load(f)
            except (OSError, ValueError):
                pass
        #if the installer put myzap next to this file, it is used without asking the user
        if "myzap_folder" not in config and os.path.exists(os.path.join(BUNDLED_MYZAP, "package.json")):
            config["myzap_folder"] = BUNDLED_MYZAP
        return config

    def save_config(self):
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(self.config, f, ensure_ascii=False, indent=2)

    def read_myzap_token(self):
        #reads the line TOKEN=... from the .env file inside the myzap folder
        env_file = os.path.join(self.config.get("myzap_folder", ""), ".env")
        try:
            with open(env_file, encoding="utf-8", errors="replace") as f:
                for line in f:
                    key, _, value = line.partition("=")
                    if key.strip() == "TOKEN":
                        return value.split("#")[0].strip().strip('"').strip("'")
        except OSError:
            pass
        return ""

    def apply_session_settings(self):
        #checks the 3 session fields, saves them for the next time and passes them to tax-notifier.py
        values = {key: var.get().strip() for key, var in self.session_vars.items()}
        if not all(values.values()):
            messagebox.showwarning("Sessão", "Preencha o token da API, o nome da sessão e o número do administrador.")
            return False
        #the session name becomes a folder inside myzap, so it only accepts simple characters
        if not re.fullmatch(r"[A-Za-z0-9_-]+", values["session"]):
            messagebox.showwarning("Sessão", "O nome da sessão pode ter só letras sem acento, números, - e _.")
            return False
        #a session that disconnected was deleted and myzap doesnt accept it again
        if values["session"] in self.config.get("used_sessions", []):
            messagebox.showwarning("Sessão", f"A sessão \"{values['session']}\" foi desconectada e não pode ser "
                                             "usada de novo. Digite um nome novo.")
            return False
        #the number is sent to the api as it is, so it accepts only digits
        values["admin"] = "".join(c for c in values["admin"] if c.isdigit())
        if len(values["admin"]) < 12:
            messagebox.showwarning("Número do administrador",
                                   "Digite o número com DDI e DDD, ex.: 5524999999999.")
            return False
        self.session_vars["admin"].set(values["admin"])
        self.config.update(values)
        #the key field existed in an earlier version, the name is used as the key now
        self.config.pop("session_key", None)
        #a new session was given, so the disconnect warning is no longer needed
        self.config.pop("last_disconnect", None)
        self.save_config()
        notifier.API_TOKEN = values["api_token"]
        notifier.SESSION = values["session"]
        notifier.SESSION_KEY = values["session"]
        notifier.ADMIN = values["admin"]
        return True

    def continue_to_main(self):
        if self.apply_session_settings():
            self.show_main_screen()

    def choose_myzap_folder(self):
        folder = filedialog.askdirectory(title="Escolha a pasta do MyZap")
        if not folder:
            return None
        #the myzap folder always has a package.json, thats the file npm start reads
        if not os.path.exists(os.path.join(folder, "package.json")):
            messagebox.showerror("Pasta do MyZap",
                                 "Essa pasta não parece ser a do MyZap (não tem o arquivo package.json).")
            return None
        self.config["myzap_folder"] = folder
        self.save_config()
        self.folder_var.set("Pasta do MyZap: " + folder)
        return folder

    def find_npm(self):
        #the node.js from the installer comes first, so it doesnt depend on what else is installed on the computer
        if os.path.exists(BUNDLED_NPM):
            return BUNDLED_NPM
        npm = shutil.which("npm")
        if npm:
            return npm
        for place in NPM_PLACES:
            if os.path.exists(place):
                return place
        return None

    def server_online(self):
        #any answer from the server means it is running, only a refused connection means it is off
        try:
            requests.get(notifier.LOCAL_SERVER, timeout=3)
            return True
        except requests.exceptions.RequestException:
            return False

    def start_server(self):
        if self.server_starting:
            return
        if self.server_process and self.server_process.poll() is None:
            self.session_status.set("O servidor já está rodando.")
            return
        folder = self.config.get("myzap_folder")
        if not folder or not os.path.exists(os.path.join(folder, "package.json")):
            folder = self.choose_myzap_folder()
            if not folder:
                return
        npm = self.find_npm()
        if not npm:
            messagebox.showerror("Node.js", "Não foi encontrado o Node.js neste computador.\n"
                                            "Instale pelo site https://nodejs.org e tente de novo.")
            return
        self.server_starting = True
        self.server_button.state(["disabled"])
        self.session_status.set("Iniciando o servidor MyZap...")
        threading.Thread(target=self.server_worker, args=(npm, folder), daemon=True).start()

    def server_worker(self, npm, folder):
        try:
            if self.server_online():
                self.queue.put(("server_ok", "O servidor já estava rodando. Agora clique em \"Gerar QR Code\"."))
                return

            #same as typing npm start inside the myzap folder
            env = os.environ.copy()
            #npm needs node, which is in the same folder, so it is added to the PATH in case it is missing
            env["PATH"] = os.path.dirname(npm) + os.pathsep + env.get("PATH", "")
            extra = {}
            if os.name == "nt":
                #doesnt open the black terminal window on windows
                extra["creationflags"] = subprocess.CREATE_NO_WINDOW
            else:
                #puts the server in its own group so it can be closed together with node and chrome
                extra["start_new_session"] = True
            self.server_log = open(SERVER_LOG, "w", encoding="utf-8", errors="replace")
            self.server_process = subprocess.Popen([npm, "start"], cwd=folder, env=env,
                                                   stdout=self.server_log, stderr=subprocess.STDOUT,
                                                   stdin=subprocess.DEVNULL, **extra)

            #waits up to 1 minute for the server to answer
            for _ in range(60):
                if self.server_process.poll() is not None:
                    self.queue.put(("server_error", "O servidor MyZap fechou sozinho. Veja o arquivo "
                                                    f"{SERVER_LOG} para saber o motivo."))
                    return
                if self.server_online():
                    self.queue.put(("server_ok", "Servidor iniciado. Agora clique em \"Gerar QR Code\"."))
                    return
                time.sleep(1)
            self.queue.put(("server_error", "O servidor demorou demais para responder. Veja o arquivo "
                                            f"{SERVER_LOG} e tente de novo."))
        except Exception as e:
            self.queue.put(("server_error", f"{type(e).__name__}: {e}"))

    def server_done(self, message):
        self.server_starting = False
        self.server_button.state(["!disabled"])
        self.session_status.set(message)

    def stop_server(self):
        #closes the server only if it was started by this window, together with node and chrome
        process = self.server_process
        if process and process.poll() is None:
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
                else:
                    os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=10)
            except Exception:
                pass
        if self.server_log:
            self.server_log.close()

    def generate_qr(self):
        if self.qr_loading:
            return
        if not self.apply_session_settings():
            return
        self.qr_loading = True
        self.qr_button.state(["disabled"])
        self.session_status.set("Abrindo o WhatsApp Web... na primeira vez isso pode levar até 3 minutos.")
        threading.Thread(target=self.qr_worker, args=(True,), daemon=True).start()

    def qr_worker(self, start):
        #runs in the background so the window doesnt freeze while the api opens the session
        try:
            if start:
                notifier.start_session()
            #instead of waiting a fixed 20 seconds like in the terminal, it keeps asking until the qr code is ready
            #myzap has to open its browser and load whatsapp web first, which took more than 1 minute on the client's computer,
            #so it waits up to 3 minutes (90 x 2s)
            for _ in range(90):
                png = notifier.get_qr_code()
                if png:
                    self.queue.put(("qr", png))
                    return
                if not start:
                    break
                time.sleep(2)
            self.queue.put(("qr_error", "O QR Code não ficou pronto. Se o WhatsApp já estiver conectado, "
                                        "clique em \"Continuar\". Se não, tente gerar de novo."))
        except requests.exceptions.ConnectionError:
            self.queue.put(("qr_error", "Não foi possível falar com o servidor MyZap em "
                                        f"{notifier.LOCAL_SERVER}. Clique em \"Iniciar servidor\" primeiro."))
        except Exception as e:
            self.queue.put(("qr_error", f"{type(e).__name__}: {e}"))

    def show_qr(self, png):
        self.qr_loading = False
        self.qr_button.state(["!disabled"])
        self.qr_button.configure(text="Gerar novamente")
        #tkinter reads png directly, it just needs it as base64 text
        image = tk.PhotoImage(data=base64.b64encode(png))
        #small qr codes are hard for the phone camera, so they are doubled in size
        if image.width() < 200:
            image = image.zoom(2)
        #keeps a reference, if not python deletes the image and the label goes blank
        self.qr_image = image
        self.qr_label.configure(image=image, text="", width=image.width(), height=image.height())
        self.session_status.set(f"QR Code gerado às {datetime.now().strftime('%H:%M:%S')}. "
                                "Ele é atualizado sozinho a cada 20 segundos.")
        #whatsapp qr codes expire quickly, so it asks the api for the new one from time to time
        self.qr_refresh_job = self.root.after(20000, self.refresh_qr)

    def refresh_qr(self):
        self.qr_refresh_job = None
        if self.qr_loading:
            return
        self.qr_loading = True
        threading.Thread(target=self.qr_worker, args=(False,), daemon=True).start()

    def qr_failed(self, message):
        self.qr_loading = False
        self.qr_button.state(["!disabled"])
        self.session_status.set(message)

    def show_main_screen(self):
        #stops the qr code refresh before leaving the first screen
        if self.qr_refresh_job:
            self.root.after_cancel(self.qr_refresh_job)
            self.qr_refresh_job = None
        self.session_frame.destroy()
        self.session_frame = None

        body = tk.Frame(self.root, bg=WHITE)
        body.pack(fill="both", expand=True, padx=20, pady=16)
        #kept so it can be closed when the user has to go back to the first screen
        self.main_frame = body

        left = tk.Frame(body, bg=WHITE)
        left.pack(side="left", fill="y")
        right = tk.Frame(body, bg=WHITE)
        right.pack(side="left", fill="both", expand=True, padx=(24, 0))

        self.build_file_picker(left)
        self.build_dates_table(left)
        self.build_run_area(left)
        self.build_excluded_list(right)
        self.build_log(right)

    #---------- layout ----------

    def setup_style(self):
        style = ttk.Style()
        #'clam' lets us change button colors on both Windows and Mac
        style.theme_use("clam")
        style.configure("Green.TButton", background=GREEN, foreground=WHITE, borderwidth=0,
                        focusthickness=0, padding=(14, 8), font=("Segoe UI", 10, "bold"))
        style.map("Green.TButton",
                  background=[("disabled", "#A9CCB5"), ("active", GREEN_DARK)],
                  foreground=[("disabled", WHITE)])
        style.configure("Outline.TButton", background=WHITE, foreground=GREEN, bordercolor=GREEN,
                        borderwidth=1, padding=(10, 5), font=("Segoe UI", 9, "bold"))
        style.map("Outline.TButton", background=[("active", GREEN_LIGHT)])

    def build_header(self):
        header = tk.Frame(self.root, bg=GREEN, height=56)
        header.pack(fill="x")
        tk.Label(header, text="Notificador de IPVA", bg=GREEN, fg=WHITE,
                 font=("Segoe UI", 16, "bold")).pack(side="left", padx=20, pady=12)

    def section_title(self, parent, text):
        tk.Label(parent, text=text, bg=WHITE, fg=GREEN_DARK,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(0, 6))

    def build_file_picker(self, parent):
        self.section_title(parent, "Planilha (.csv)")
        row = tk.Frame(parent, bg=WHITE)
        row.pack(fill="x", pady=(0, 8))

        #the last spreadsheet used comes back selected, so the next day the user only clicks "Executar envio"
        last_file = self.config.get("last_file", "")
        self.file_var = tk.StringVar(value=last_file if os.path.exists(last_file) else "")
        entry = tk.Entry(row, textvariable=self.file_var, width=34, state="readonly",
                         readonlybackground=GREEN_LIGHT, fg=TEXT, relief="flat",
                         highlightthickness=1, highlightbackground=GREEN)
        entry.pack(side="left", ipady=5)
        ttk.Button(row, text="Procurar...", style="Outline.TButton",
                   command=self.choose_file).pack(side="left", padx=(8, 0))

        #treats the spreadsheet that comes from the system (same as data-treatment.py) and selects the treated one
        self.prepare_button = ttk.Button(parent, text="Preparar planilha", style="Outline.TButton",
                                         command=self.prepare_datasheet)
        self.prepare_button.pack(anchor="w", pady=(0, 18))

    def build_dates_table(self, parent):
        self.section_title(parent, "Datas de vencimento")

        table = tk.Frame(parent, bg=GREEN, bd=0)
        table.pack(anchor="w")

        #table header
        tk.Label(table, text="Final da placa", bg=GREEN, fg=WHITE, width=14,
                 font=("Segoe UI", 10, "bold"), pady=6).grid(row=0, column=0, sticky="nsew")
        tk.Label(table, text="Vencimento (DD/MM/AAAA)", bg=GREEN, fg=WHITE, width=24,
                 font=("Segoe UI", 10, "bold"), pady=6).grid(row=0, column=1, sticky="nsew")

        dates = self.load_dates()
        self.date_entries = {}
        for i in range(10):
            digit = str(i)
            #alternates the row colors so the table is easier to read
            bg = WHITE if i % 2 == 0 else GREEN_LIGHT
            tk.Label(table, text=digit, bg=bg, fg=TEXT, font=("Segoe UI", 10, "bold"),
                     pady=4).grid(row=i + 1, column=0, sticky="nsew", padx=(1, 0), pady=(0, 1))
            cell = tk.Frame(table, bg=bg)
            cell.grid(row=i + 1, column=1, sticky="nsew", padx=(0, 1), pady=(0, 1))
            entry = tk.Entry(cell, width=14, justify="center", relief="flat", bg=WHITE, fg=TEXT,
                             highlightthickness=1, highlightbackground="#C8E6C9", highlightcolor=GREEN)
            entry.insert(0, dates.get(digit, ""))
            entry.pack(pady=3)
            self.date_entries[digit] = entry

        ttk.Button(parent, text="Salvar datas", style="Outline.TButton",
                   command=self.save_dates).pack(anchor="w", pady=(8, 18))

    def build_run_area(self, parent):
        self.run_button = ttk.Button(parent, text="Executar envio", style="Green.TButton",
                                     command=self.run)
        self.run_button.pack(anchor="w")
        self.status_var = tk.StringVar(value="Pronto.")
        tk.Label(parent, textvariable=self.status_var, bg=WHITE, fg=GREEN_DARK,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(6, 0))

    def build_excluded_list(self, parent):
        self.section_title(parent, "Empresas excluídas (não recebem mensagem)")
        frame = tk.Frame(parent, bg=GREEN, padx=1, pady=1)
        frame.pack(fill="x")
        self.excluded_box = tk.Listbox(frame, height=5, bg=WHITE, fg=TEXT, relief="flat", font=("Segoe UI", 9),
                                       selectbackground=GREEN, selectforeground=WHITE, activestyle="none")
        scroll = ttk.Scrollbar(frame, command=self.excluded_box.yview)
        self.excluded_box.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.excluded_box.pack(side="left", fill="x", expand=True)
        #the saved list, or the names that were written in data-treatment.py the first time
        for name in self.config.get("excluded_names", treatment.DEFAULT_EXCLUDED):
            self.excluded_box.insert("end", name)

        row = tk.Frame(parent, bg=WHITE)
        row.pack(fill="x", pady=(6, 16))
        self.excluded_entry = tk.Entry(row, relief="flat", bg=WHITE, fg=TEXT, highlightthickness=1,
                                       highlightbackground=GREEN, highlightcolor=GREEN_DARK)
        self.excluded_entry.pack(side="left", fill="x", expand=True, ipady=4)
        #enter also adds the name
        self.excluded_entry.bind("<Return>", lambda event: self.add_excluded())
        ttk.Button(row, text="Adicionar", style="Outline.TButton",
                   command=self.add_excluded).pack(side="left", padx=(8, 0))
        ttk.Button(row, text="Remover selecionada", style="Outline.TButton",
                   command=self.remove_excluded).pack(side="left", padx=(8, 0))

    def build_log(self, parent):
        self.section_title(parent, "Andamento")
        frame = tk.Frame(parent, bg=GREEN, padx=1, pady=1)
        frame.pack(fill="both", expand=True)
        #width is only the starting size (the default 80 characters made the window too wide), it grows with the window
        self.log = tk.Text(frame, width=50, height=12, bg=WHITE, fg=TEXT, relief="flat", wrap="word",
                           font=("Consolas", 9), state="disabled", padx=8, pady=6)
        scroll = ttk.Scrollbar(frame, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)

    #---------- actions ----------

    def choose_file(self):
        path = filedialog.askopenfilename(title="Escolha a planilha",
                                          filetypes=[("Planilha CSV", "*.csv"), ("Todos os arquivos", "*.*")])
        if path:
            self.set_file(path)

    def set_file(self, path):
        self.file_var.set(path)
        self.config["last_file"] = path
        self.save_config()

    #---------- excluded companies ----------

    def excluded_names(self):
        return list(self.excluded_box.get(0, "end"))

    def save_excluded(self):
        self.config["excluded_names"] = self.excluded_names()
        self.save_config()

    def add_excluded(self):
        #the names in the spreadsheet are in capital letters, so the new name is too
        name = " ".join(self.excluded_entry.get().split()).upper()
        if not name:
            return
        if name in self.excluded_names():
            messagebox.showinfo("Empresas excluídas", "Esse nome já está na lista.")
            return
        self.excluded_box.insert("end", name)
        self.excluded_box.see("end")
        self.excluded_entry.delete(0, "end")
        self.save_excluded()

    def remove_excluded(self):
        selected = self.excluded_box.curselection()
        if not selected:
            messagebox.showinfo("Empresas excluídas", "Clique em um nome da lista para selecionar e depois em \"Remover selecionada\".")
            return
        name = self.excluded_box.get(selected[0])
        if not messagebox.askyesno("Empresas excluídas", f"Tirar \"{name}\" da lista?\n\nEssa empresa vai voltar a receber mensagens."):
            return
        self.excluded_box.delete(selected[0])
        self.save_excluded()

    #---------- spreadsheet treatment ----------

    def prepare_datasheet(self):
        if self.running:
            return
        file = self.file_var.get()
        if not file:
            messagebox.showwarning("Planilha", "Escolha a planilha que veio do sistema antes de preparar.")
            return
        if file.lower().endswith("_tratada.csv"):
            messagebox.showinfo("Planilha", "Essa planilha já foi preparada. Para preparar de novo, escolha a planilha original que veio do sistema.")
            return
        output = treatment.treated_path(file)
        #the treated spreadsheet keeps the progress of the sending (Status column), so overwriting it starts everything again
        if os.path.exists(output) and not messagebox.askyesno(
                "Planilha já preparada",
                f"Já existe uma planilha preparada:\n{os.path.basename(output)}\n\n"
                "Se preparar de novo, o andamento do envio salvo nela (quem já recebeu) será perdido "
                "e todos receberão a mensagem de novo.\n\nPreparar de novo mesmo assim?"):
            return
        try:
            output, stats = treatment.treat_datasheet(file, self.excluded_names())
        except KeyError as e:
            messagebox.showerror("Planilha", f"A planilha não tem a coluna {e}. Confira se é a planilha certa.")
            return
        except Exception as e:
            messagebox.showerror("Planilha", f"Não foi possível preparar a planilha.\n\n{type(e).__name__}: {e}")
            return
        self.set_file(output)
        self.status_var.set("Planilha preparada e selecionada.")
        self.write_log(f"--- Planilha preparada: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')} ---\n"
                       f"Linhas na planilha original: {stats['total']}\n"
                       f"Retiradas sem placa: {stats['sem_placa']}\n"
                       f"Retiradas da lista de empresas excluídas: {stats['empresas']}\n"
                       f"Retiradas por estarem repetidas: {stats['duplicadas']}\n"
                       f"Linhas na planilha preparada: {stats['final']}\n"
                       f"Salva em: {output}\n\n")

    def check_prepared(self, file):
        #the progress (who already received) is saved only in the prepared spreadsheet, so sending from the original
        #would send the message again to everyone; returns the file to use, or None to cancel
        if file.lower().endswith("_tratada.csv"):
            return file
        prepared = treatment.treated_path(file)
        if os.path.exists(prepared):
            if messagebox.askyesno("Planilha já preparada",
                                   "Essa planilha já foi preparada. O envio deve usar a planilha preparada, "
                                   "que guarda quem já recebeu a mensagem.\n\n"
                                   f"Usar a planilha preparada ({os.path.basename(prepared)})?"):
                self.set_file(prepared)
                return prepared
            #sending from the original is not allowed, it would repeat the messages
            return None
        if messagebox.askyesno("Planilha não preparada",
                               "Essa planilha ainda não foi preparada (empresas excluídas, repetidas e sem placa "
                               "não foram retiradas). O recomendado é clicar em \"Preparar planilha\" antes.\n\n"
                               "Continuar mesmo assim?"):
            return file
        return None

    def load_dates(self):
        #uses the saved dates if they exist, if not the ones written in tax-notifier.py
        if os.path.exists(DATES_FILE):
            try:
                with open(DATES_FILE, encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, ValueError):
                pass
        return dict(notifier.placas)

    def read_dates(self):
        #checks every date in the table, marks the wrong ones in red and returns None if any is wrong
        dates = {}
        wrong = []
        for digit, entry in self.date_entries.items():
            value = entry.get().strip()
            try:
                datetime.strptime(value, "%d/%m/%Y")
                entry.configure(bg=WHITE)
                dates[digit] = value
            except ValueError:
                entry.configure(bg=ERROR)
                wrong.append(digit)
        if wrong:
            messagebox.showerror("Datas inválidas",
                                 "Corrija as datas dos finais: " + ", ".join(wrong) +
                                 "\nUse o formato DD/MM/AAAA.")
            return None
        return dates

    def save_dates(self):
        dates = self.read_dates()
        if dates is None:
            return False
        with open(DATES_FILE, "w", encoding="utf-8") as f:
            json.dump(dates, f, ensure_ascii=False, indent=2)
        self.status_var.set("Datas salvas.")
        return True

    def run(self):
        if self.running:
            return
        file = self.file_var.get()
        if not file:
            messagebox.showwarning("Planilha", "Escolha a planilha (.csv) antes de executar.")
            return
        file = self.check_prepared(file)
        if not file:
            return
        dates = self.read_dates()
        if dates is None:
            return
        if not messagebox.askyesno("Confirmar envio",
                                   "Isso vai enviar mensagens reais pelo WhatsApp.\n\nDeseja continuar?"):
            return
        self.save_dates()

        self.running = True
        self.run_button.state(["disabled"])
        self.prepare_button.state(["disabled"])
        self.status_var.set("Enviando... isso pode levar algumas horas.")
        self.write_log(f"--- Início: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')} ---\n")
        threading.Thread(target=self.worker, args=(file, dates), daemon=True).start()

    def worker(self, file, dates):
        #runs in the background so the window doesnt freeze during the 30-40s pauses
        old_stdout = sys.stdout
        sys.stdout = QueueWriter(self.queue)
        try:
            notifier.placas = dates
            result = notifier.result_datasheet(file)
            if result == "disconnected":
                session = notifier.SESSION
                self.delete_session(session)
                self.queue.put(("disconnected", session))
            else:
                self.queue.put(("done", None))
        except Exception as e:
            self.queue.put(("error", f"{type(e).__name__}: {e}"))
        finally:
            sys.stdout = old_stdout

    def delete_session(self, session):
        #runs in the worker thread: deletes the session in the api and then its folder, because myzap leaves the folder behind
        notifier.delete_session()
        folder = os.path.join(self.config.get("myzap_folder", ""), "instances", session)
        if not session or not os.path.isdir(folder):
            return
        #chrome can take a few seconds to release the files after the logout, so it tries again
        for _ in range(5):
            try:
                shutil.rmtree(folder)
                print(f"Pasta da sessao excluida: {folder}")
                return
            except OSError:
                time.sleep(3)
        print(f"Nao foi possivel excluir a pasta {folder}, ela pode ser apagada manualmente")

    def handle_disconnect(self, session):
        #the session is marked as used, so it cant be typed again, and the fields are emptied for the new one
        used = self.config.setdefault("used_sessions", [])
        if session not in used:
            used.append(session)
        self.config["last_disconnect"] = {"session": session, "when": datetime.now().strftime("%d/%m/%Y às %H:%M")}
        self.config.pop("session", None)
        self.config.pop("session_key", None)
        self.save_config()
        notifier.SESSION = ""
        notifier.SESSION_KEY = ""
        messagebox.showerror("WhatsApp desconectado",
                             "O WhatsApp desconectou durante o envio, que foi interrompido.\n\n"
                             f"A sessão \"{session}\" foi excluída. A planilha foi salva e os números que não "
                             "receberam a mensagem serão tentados no próximo envio.\n\n"
                             "Crie uma nova sessão com outro nome e escaneie o QR Code de novo.")
        #goes back to the first screen to create the new session
        self.main_frame.destroy()
        self.main_frame = None
        self.show_session_screen()

    def poll_queue(self):
        #tkinter can only be changed from the main thread, so the worker sends messages through the queue
        try:
            while True:
                kind, value = self.queue.get_nowait()
                #qr code messages are ignored if the user already left the first screen
                if kind in ("qr", "qr_error", "server_ok", "server_error"):
                    if self.session_frame is None:
                        self.server_starting = False
                        continue
                    if kind == "qr":
                        self.show_qr(value)
                    elif kind == "qr_error":
                        self.qr_failed(value)
                    else:
                        self.server_done(value)
                elif kind == "log":
                    self.write_log(value)
                elif kind == "done":
                    self.finish("Concluído. Relatório enviado ao administrador.")
                elif kind == "disconnected":
                    self.finish("Parado: WhatsApp desconectado.")
                    self.handle_disconnect(value)
                elif kind == "error":
                    self.write_log(f"\nERRO: {value}\n")
                    self.finish("Erro durante a execução.")
                    messagebox.showerror("Erro", value)
        except queue.Empty:
            pass
        self.root.after(100, self.poll_queue)

    def finish(self, message):
        self.running = False
        self.run_button.state(["!disabled"])
        self.prepare_button.state(["!disabled"])
        self.status_var.set(message)
        self.write_log(f"--- Fim: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')} ---\n\n")

    def write_log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    def on_close(self):
        if self.running and not messagebox.askyesno(
                "Envio em andamento",
                "O envio ainda está rodando. Se fechar agora, o progresso de hoje não será salvo na planilha.\n\nFechar mesmo assim?"):
            return
        self.stop_server()
        self.root.destroy()


def set_window_icon(root):
    icon = os.path.join(BASE_DIR, "icone.ico")
    #.ico files only work as window icons on windows
    if os.name != "nt" or not os.path.exists(icon):
        return
    try:
        #without this, windows groups the window under python and shows the python icon in the taskbar
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("NotificadorIPVA")
        #default= also puts the icon on the message boxes and the file picker
        root.iconbitmap(default=icon)
    except Exception:
        pass


if __name__ == "__main__":
    root = tk.Tk()
    set_window_icon(root)
    App(root)
    root.mainloop()
