import subprocess
import sys


def test_importing_the_cli_does_not_load_the_model_runtime() -> None:
    probe = "import sys, quorum.cli; print(sorted({'fastembed', 'onnxruntime'} & set(sys.modules)))"

    result = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True
    )

    assert result.stdout == "[]\n"
