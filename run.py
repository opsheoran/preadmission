import atexit
import os
import py_compile
import signal
import socket
import subprocess
import sys
import time

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_SKIP_DIRS = {'__pycache__', '.git', 'logs', 'backups', 'venv', '.venv', 'node_modules', 'uploads', 'instance'}


def _scan_watch_mtimes():
    snap = {}
    for top_file in ('run.py', '.env'):
        p = os.path.join(_BASE_DIR, top_file)
        try:
            snap[p] = os.stat(p).st_mtime_ns
        except OSError:
            pass
    for sub_dir in ('app', 'tools'):
        scan_dir = os.path.join(_BASE_DIR, sub_dir)
        if not os.path.isdir(scan_dir):
            continue
        for root, dirs, files in os.walk(scan_dir):
            dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
            for fn in files:
                if fn.endswith('.py'):
                    p = os.path.join(root, fn)
                    try:
                        snap[p] = os.stat(p).st_mtime_ns
                    except OSError:
                        pass
    return snap


def _wait_port_free(host, port, timeout=5.0):
    check_host = '127.0.0.1' if host in ('0.0.0.0', '', '::') else host
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.25)
            if s.connect_ex((check_host, port)) != 0:
                return True
        time.sleep(0.15)
    return False


def _watch_parent_exit(parent_pid):
    if not parent_pid or os.name != 'nt':
        return
    import ctypes
    import threading

    def _waiter():
        h = ctypes.windll.kernel32.OpenProcess(0x00100000, False, int(parent_pid))
        if not h:
            return
        try:
            ctypes.windll.kernel32.WaitForSingleObject(h, 0xFFFFFFFF)
        finally:
            ctypes.windll.kernel32.CloseHandle(h)
        os._exit(0)

    threading.Thread(target=_waiter, daemon=True, name='parent-watchdog').start()


def _run_supervisor(host, port, use_waitress_flag=False):
    """
    Production-safe auto-reload supervisor (OWASP safe: debug=False, zero Werkzeug debugger).
    Automatically recycles the worker (~1s) whenever Python files change after syntax-checking them.
    """
    worker_cmd = [sys.executable, os.path.abspath(__file__), '--worker', '--parent-pid', str(os.getpid())]
    if use_waitress_flag:
        worker_cmd.append('--waitress')
    child = None
    stopping = False

    def _stop_child():
        nonlocal child
        if child is None:
            return
        if child.poll() is None:
            try:
                child.terminate()
                child.wait(timeout=5)
            except Exception:
                try:
                    child.kill()
                    child.wait(timeout=3)
                except Exception:
                    pass
        child = None

    def _handle_stop(signum, _frame):
        nonlocal stopping
        stopping = True
        _stop_child()
        sys.exit(0)

    atexit.register(_stop_child)
    for sig_name in ('SIGINT', 'SIGTERM', 'SIGBREAK'):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_stop)
            except Exception:
                pass

    def _start_child():
        nonlocal child
        _wait_port_free(host, port, timeout=4.0)
        child = subprocess.Popen(worker_cmd, cwd=_BASE_DIR)
        print(f" * [PreAdm Supervisor] Started worker PID={child.pid} on http://{host}:{port} (auto-reload ON)", flush=True)

    last_snap = _scan_watch_mtimes()
    _start_child()

    while not stopping:
        time.sleep(1.5)
        if stopping:
            break
        if child is not None and child.poll() is not None:
            child = None
            time.sleep(1.5)
            if not stopping:
                last_snap = _scan_watch_mtimes()
                _start_child()
            continue

        cur_snap = _scan_watch_mtimes()
        changed = [p for p, mt in cur_snap.items() if last_snap.get(p) != mt] + [p for p in last_snap if p not in cur_snap]
        if not changed:
            continue

        time.sleep(0.6)
        cur_snap = _scan_watch_mtimes()
        changed = [p for p, mt in cur_snap.items() if last_snap.get(p) != mt] + [p for p in last_snap if p not in cur_snap]

        syntax_ok = True
        for p in changed:
            if p.endswith('.py') and os.path.isfile(p):
                try:
                    py_compile.compile(p, doraise=True)
                except py_compile.PyCompileError as ex:
                    print(f" * [PreAdm Supervisor] Skipping reload (syntax error in {os.path.relpath(p, _BASE_DIR)}): {ex}", flush=True)
                    syntax_ok = False
                    break

        last_snap = cur_snap
        if not syntax_ok:
            continue

        rel_list = ', '.join(os.path.relpath(p, _BASE_DIR) for p in changed[:5])
        print(f" * [PreAdm Supervisor] Detected change in [{rel_list}] -> reloading worker...", flush=True)
        _stop_child()
        if not stopping:
            _start_child()


def _serve_worker(host, port):
    if '--parent-pid' in sys.argv:
        try:
            _watch_parent_exit(int(sys.argv[sys.argv.index('--parent-pid') + 1]))
        except Exception:
            pass
    from app import create_app
    app = create_app()
    debug_mode = os.environ.get('FLASK_DEBUG', '').lower() in ('1', 'true', 'yes')
    use_waitress = ('--waitress' in sys.argv) or (os.environ.get('USE_WAITRESS', '').lower() in ('1', 'true', 'yes'))
    if use_waitress and not debug_mode:
        try:
            from waitress import serve
            threads = int(os.environ.get('WAITRESS_THREADS', '32'))
            conn_limit = int(os.environ.get('WAITRESS_CONN_LIMIT', '1000'))
            backlog = int(os.environ.get('WAITRESS_BACKLOG', '1024'))
            print(f" * [PreAdm Worker] Serving via Waitress WSGI on http://{host}:{port} (threads={threads})", flush=True)
            serve(app, host=host, port=port, threads=threads, connection_limit=conn_limit, backlog=backlog, channel_timeout=120)
            return
        except ImportError:
            pass
    app.run(host=host, port=port, debug=debug_mode, use_reloader=False, threaded=True)


# WSGI entrypoint compatibility (avoid booting Flask inside lightweight supervisor parent)
if __name__ != '__main__':
    from app import create_app
    app = create_app()

if __name__ == '__main__':
    port = int(os.environ.get('PORT', '5013'))
    host = os.environ.get('HOST', '0.0.0.0')
    is_worker = '--worker' in sys.argv
    no_reload = '--no-reload' in sys.argv
    use_waitress_flag = '--waitress' in sys.argv
    auto_reload = (not no_reload) and (os.environ.get('PREADM_AUTO_RELOAD', 'true').lower() != 'false')
    if auto_reload and not is_worker:
        _run_supervisor(host, port, use_waitress_flag=use_waitress_flag)
    else:
        _serve_worker(host, port)
