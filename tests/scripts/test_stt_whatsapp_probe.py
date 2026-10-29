"""Owner probe must reject redirected audio caches before entering the STT pipeline."""
from contextlib import nullcontext
from unittest.mock import AsyncMock, patch

import pytest

from hermes_constants import get_hermes_home
from scripts import stt_whatsapp_probe


@pytest.mark.parametrize("link_root", ["cache", "audio"])
@pytest.mark.parametrize("path_kind", ["canonical", "alias"])
def test_probe_refuses_cache_redirect_into_nested_profile(monkeypatch, link_root, path_kind):
    home = get_hermes_home()
    foreign = home / "profiles/other/cache/audio/private.ogg"
    foreign.parent.mkdir(parents=True)
    foreign.write_bytes(b"private fixture")
    if link_root == "cache":
        (home / "cache").symlink_to(foreign.parent.parent, target_is_directory=True)
    else:
        (home / "cache").mkdir()
        (home / "cache/audio").symlink_to(foreign.parent, target_is_directory=True)
    path = foreign if path_kind == "canonical" else home / "cache/audio/private.ogg"
    monkeypatch.setattr("sys.argv", ["stt_whatsapp_probe", "--expected-profile", home.name, str(path)])
    with patch("gateway.run._profile_runtime_scope", return_value=nullcontext()), \
            patch.object(stt_whatsapp_probe, "probe", new_callable=AsyncMock, return_value=True) as pipeline, \
            patch("tools.transcription_tools.transcribe_audio") as provider:
        with pytest.raises(SystemExit) as error:
            stt_whatsapp_probe.main()
        assert error.value.code == 2
        pipeline.assert_not_called()
        provider.assert_not_called()
