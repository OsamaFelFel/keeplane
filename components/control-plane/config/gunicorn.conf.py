bind = "0.0.0.0:3000"
workers = 1
threads = 8
timeout = 330
accesslog = "-"
errorlog = "-"
forwarded_allow_ips = ""
worker_tmp_dir = "/dev/shm"


def on_starting(server):
    # Does nothing unless the app's TLS listener is turned on (config.app_tls).
    from config.app_tls import on_starting as start

    start()


def post_worker_init(worker):
    import os
    import time

    # Load an installed personal-data detector now, not on the first request.
    from personal_data.inspection import warm_up

    warm_up()

    if os.environ.get("FIRST_ADMIN_PASSWORD_FILE"):
        from common.stores import stores
        from django.db import connections

        stores()
        connections.close_all()

    if os.environ.get("KEEPLANE_APP_TLS") == "1" and not worker.cfg.certfile:
        import threading

        from model_registry.gateway_link import log_expiry_daily

        threading.Thread(
            target=log_expiry_daily, args=(os.environ,), daemon=True
        ).start()

    if worker.cfg.certfile:
        # The TLS server. Readiness asks it for an answer, so it gives none
        # until an installed detector has loaded (bounded; see
        # personal_data.inspection).
        from personal_data.inspection import detection_starting

        while detection_starting():
            worker.notify()
            time.sleep(0.5)
