ERROR_SEVERITY = 3


def quiet_onnxruntime() -> None:
    import onnxruntime  # noqa: PLC0415

    onnxruntime.set_default_logger_severity(ERROR_SEVERITY)
