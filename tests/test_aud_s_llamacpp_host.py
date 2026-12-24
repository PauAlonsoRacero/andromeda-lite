from app.core import llamacpp_policy as pol


def test_host_duplicado_no_loopback_se_detecta():
    assert pol.check_final_argv(["b", "--host", "127.0.0.1", "--offline", "--host", "0.0.0.0"])
    assert pol.check_final_argv(["b", "--host", "127.0.0.1", "--offline", "--host=0.0.0.0"])
    assert not [x for x in pol.check_final_argv(["b", "--host", "127.0.0.1", "--offline"]) if "loopback" in x]
