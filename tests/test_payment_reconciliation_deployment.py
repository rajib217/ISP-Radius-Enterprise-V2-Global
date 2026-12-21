from pathlib import Path


ROOT = Path(__file__).parents[1]


def test_payment_reconciliation_systemd_unit_is_hardened_and_uses_restricted_service_user():
    unit = (
        ROOT / "deploy" / "systemd"
        / "isp-radius-payment-reconciliation-worker.service"
    ).read_text(encoding="utf-8")

    required_directives = (
        "User=isp-radius",
        "Group=isp-radius",
        "EnvironmentFile=/etc/isp-radius/payment-reconciliation.env",
        "ExecStart=/opt/isp-radius/venv/bin/isp-radius-payment-reconciliation-worker",
        "Restart=on-failure",
        "NoNewPrivileges=true",
        "PrivateTmp=true",
        "ProtectSystem=strict",
        "ProtectHome=true",
        "RestrictSUIDSGID=true",
        "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6",
        "MemoryDenyWriteExecute=true",
    )
    for directive in required_directives:
        assert directive in unit


def test_payment_reconciliation_environment_template_keeps_all_providers_and_live_modes_off():
    environment = (
        ROOT / "deploy" / "systemd" / "payment-reconciliation.env.example"
    ).read_text(encoding="utf-8")

    for provider in ("SSLCOMMERZ", "STRIPE", "BKASH"):
        assert f"PAYMENT_RECONCILIATION_{provider}_ENABLED=false" in environment
        assert f"{provider}_LIVE_ENABLED=false" in environment

    assert "PAYMENT_GATEWAY_KMS_KEY_ID=CHANGE_ME_KMS_KEY_ARN" in environment
    assert "DATABASE_URL=postgresql://" in environment
    assert "sk_live_" not in environment
    assert "app_secret=" not in environment
