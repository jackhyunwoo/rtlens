from pathlib import Path

from rtlens.buildfile import check_file_references, parse_buildfile, parse_file

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def codes(bf):
    return {f.code for f in bf.findings}


def test_clean_sample_has_no_errors():
    bf = parse_file(str(SAMPLES / "qemu-aarch64.build"))
    assert bf.errors() == []
    assert len(bf.entries) == 12
    assert any(e.dest == ".bootstrap" for e in bf.entries)


def test_script_body_is_captured():
    bf = parse_file(str(SAMPLES / "qemu-aarch64.build"))
    script = next(e for e in bf.entries if e.dest == ".script")
    assert "slogger2" in script.script
    assert "+script" in script.attrs


def test_broken_sample_reports_every_class_of_error():
    bf = parse_file(str(SAMPLES / "broken.build"))
    found = codes(bf)
    assert {"QNX-BF001", "QNX-BF103", "QNX-BF110", "QNX-BF112", "QNX-BF113"} <= found
    assert len(bf.errors()) >= 5


def test_unknown_attribute_is_a_warning_not_an_error():
    bf = parse_buildfile(
        ".bootstrap = {\n startup-x\n procnto\n}\n[typo=1] /bin/a=/bin/a\n"
    )
    unknown = [f for f in bf.findings if f.code == "QNX-BF020"]
    assert unknown and unknown[0].severity == "warning"


def test_missing_bootstrap_is_fatal():
    bf = parse_buildfile("[virtual=/bin/a] /bin/a\n")
    assert "QNX-BF100" in codes(bf)


def test_procnto_before_startup_is_fatal():
    bf = parse_buildfile(".bootstrap = {\n procnto\n startup-board\n}\n")
    assert "QNX-BF103" in codes(bf)


def test_bootstrap_without_kernel_is_fatal():
    bf = parse_buildfile(".bootstrap = {\n startup-board\n}\n")
    assert "QNX-BF102" in codes(bf)


def test_duplicate_virtual_paths_are_fatal():
    bf = parse_buildfile(
        ".bootstrap = {\n startup-b\n procnto\n}\n"
        "[virtual=/bin/x] a\n"
        "[virtual=/bin/x] b\n"
    )
    assert "QNX-BF110" in codes(bf)


def test_attribute_list_replaces_previous_set():
    bf = parse_buildfile(
        ".bootstrap = {\n startup-b\n procnto\n}\n"
        "[perms=0700] /bin/one=one\n"
        "[virtual=/bin/two] two\n"
    )
    two = next(e for e in bf.entries if e.virtual == "/bin/two")
    assert "perms" not in two.attrs


def test_empty_attribute_list_resets():
    bf = parse_buildfile(
        ".bootstrap = {\n startup-b\n procnto\n}\n[perms=0700]\n[] /bin/one=one\n"
    )
    one = next(e for e in bf.entries if e.dest == "/bin/one")
    assert one.attrs == {}


def test_search_directories_accumulate():
    bf = parse_buildfile(
        "[search=/a]\n[search=/b]\n.bootstrap = {\n startup-b\n procnto\n}\n"
    )
    assert bf.search == ["/a", "/b"]
    assert bf.entries[0].attrs["search"] == "/a:/b"


def test_link_without_target_is_fatal():
    bf = parse_buildfile(
        ".bootstrap = {\n startup-b\n procnto\n}\n[type=link] /usr/lib/libc.so\n"
    )
    assert "QNX-BF112" in codes(bf)


def test_file_check_accepts_existing_relative_source(tmp_path):
    src = tmp_path / "hello"
    src.write_text("x")
    bf = parse_buildfile(
        ".bootstrap = {\n startup-b\n procnto\n}\n[virtual=/bin/hello] hello=hello\n",
        path="t.build",
    )
    findings = check_file_references(bf, sdp_root=str(tmp_path))
    assert not findings


def test_file_check_flags_missing_source(tmp_path):
    bf = parse_buildfile(
        ".bootstrap = {\n startup-b\n procnto\n}\n[virtual=/bin/hello] hello=hello\n"
    )
    findings = check_file_references(bf, sdp_root=str(tmp_path))
    assert findings and findings[0].code == "QNX-BF131"
