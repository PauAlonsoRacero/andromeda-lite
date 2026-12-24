"""Qué cambia al pasar la suite en Windows. En el resto de sistemas no hace nada.

`SOLO_POSIX`: pruebas de algo que en Windows no existe (se saltan con su motivo). `PARCIAL`: ejecutan comandos de verdad; Windows solo ofrece
aislamiento parcial y Andromeda no ejecuta nada hasta que la persona lo acepta, así que la prueba lo acepta. Lo que falle en Windows por un
error de Andromeda no va aquí: se arregla."""
from __future__ import annotations

import functools
import os
import pathlib
import sys

_BASH = "guion de bash para macOS o Linux"
_SEATBELT = "perfil de Seatbelt (macOS)"
_UNIX = "sockets Unix"
_PERMISOS = "permisos POSIX (0600)"
_FALSO = "el programa falso es un guion con #!"
SOLO_POSIX = {
    "test_installer_141.py": {"*": _BASH},
    "test_installer_linux_13.py": {"*": _BASH},
    "test_cli_13_subset.py": {"test_completion_bash_sintaxis": _BASH},
    "test_lote_r5_eval.py": {"test_7_cuenta_atras_y_sin_preguntas": _BASH},
    "test_signing_h.py": {"test_sin_credenciales_macos_marca_unsigned_y_no_falla": _BASH, "test_las_notas_avisan_de_lo_que_no_esta_firmado": _BASH},
    "test_v10_rel04_firma_sbom.py": {"test_la_clave_de_firma_solo_viene_de_secretos_y_sin_ella_no_se_firma": _BASH},
    "test_macos_14.py": {"test_picker_macos_usa_osascript_y_limpia_la_barra_final": "selector de macOS", "test_picker_macos_ruta_elegida": "selector de macOS",
                         "test_seatbelt_perfil_escribe_solo_en_proyecto_y_tmp": _SEATBELT, "test_seatbelt_comillas_en_ruta": _SEATBELT},
    "test_folder_picker_14.py": {"test_ruta_elegida_en_macos_sin_barra_final": "selector de macOS", "test_salida_no_absoluta_se_descarta": "rutas POSIX"},
    "test_new56_perfiles_aislamiento.py": {"test_cada_componente_tiene_carpeta_propia_y_no_ve_la_de_otro": _SEATBELT, "test_sin_variables_heredadas": "HOME"},
    "test_sandbox_13.py": {"test_perfil_seatbelt": _SEATBELT, "test_perfil_seatbelt_escapa_comillas_y_rechaza_control": _SEATBELT},
    "test_v10_sec01_sandbox_run.py": {"test_perfil_seatbelt_niega_home_real_y_resuelto": _SEATBELT, "test_perfil_cli_runner_niega_home_resuelto": _SEATBELT,
                                      "test_el_comando_se_envuelve_sin_red_y_la_respuesta_dice_la_verdad": "unshare (Linux)"},
    "test_cli_sandbox_07nov.py": {"test_seatbelt_solo_escribe_en_su_temporal_y_lee_sus_credenciales": _SEATBELT, "test_path_ampliado_encuentra_homebrew": "Homebrew"},
    "test_acc03_folder_lease.py": {"test_run_command_en_worktree_solo_puede_escribir_el_worktree": _SEATBELT},
    "test_ame028_raiz_proyecto_sensible.py": {"test_proyecto_normal_y_home_como_proyecto": _SEATBELT, "test_symlink_y_mayusculas": "discos que distinguen mayúsculas"},
    "test_sec_audit_28nov.py": {"test_bwrap_ve_el_interprete_fuera_de_usr_sin_montar_home": "bubblewrap (Linux)"},
    "test_and70_cableado_run_command.py": {"test_run_argv_pasa_egress_sock_y_entorno_minimo_con_grant": _UNIX, "test_sin_grants_entorno_de_siempre_y_con_proxy": _UNIX,
                                           "test_sin_decision_allow_no_se_emite_ni_se_toca_el_almacen": _UNIX, "test_segundo_plano_cablea_y_stop_all_para_el_proxy": _UNIX},
    "test_and70_egress.py": {"test_proxy_unix_con_auditoria_encadenada": _UNIX, "test_red_limitada_nativo_con_interruptor": _UNIX},
    "test_maestro12_ola1_d.py": {"test_218_segundo_proceso_rechazado_y_nombra_al_dueno": "fork", "test_242_datos_reservados_no_legibles_ni_escribibles_por_el_agente": _PERMISOS},
    "test_real_r4_orquestacion.py": {"test_modulo_colgado_timeout_y_sin_huerfanos": "grupos de procesos POSIX", "test_perf_system_fake_reducido": "grupos de procesos POSIX"},
    "test_loop_budget_141.py": {"test_kill_9_real_de_un_proceso_deja_la_ejecucion_interrumpida": "SIGKILL"},
    "test_cc26_headless.py": {"test_sigterm_real_del_proceso_da_143": "SIGTERM"},
    "test_v10_rel05_actualizaciones.py": {"test_sign_release_firma_y_verifica_y_no_guarda_claves_en_el_repo": _PERMISOS},
    "test_ola5_seg_lote5.py": {"test_gen_update_key": _PERMISOS},
    "test_audit_egress_phase5.py": {"test_chain_verifies_and_key_is_private": _PERMISOS},
    "test_ad4_be03_llamacpp.py": {"test_proceso_real_script_falso_con_processes": _FALSO},
    "test_v10_qa09_paquetes.py": {"test_un_paquete_que_no_arranca_falla_y_no_cuelga": _FALSO},
    "test_image_gen_phase9.py": {t: _FALSO for t in (
        "test_genera_guarda_semilla_y_marca_ia", "test_cola_de_tres_cancelar_la_segunda_y_resultado_de_la_tercera", "test_fallo_del_generador_se_reporta",
        "test_timeout_mata_el_proceso", "test_el_prompt_va_como_un_solo_argumento_sin_shell", "test_herramienta_y_rutas")},
    "test_hf123_skills.py": {"test_cli_ablate_mide_y_graba_el_sello": "/dev/stdin"},
    "test_fd_version_store.py": {"test_muchas_carpetas_no_agotan_descriptores": "/dev/fd"},
    "test_p75_diagnostico.py": {"test_permisos_insuficientes_y_disco": "/proc"},
    "test_real_r3_install_mcp.py": {"test_install_real": "SIGKILL y carpetas sin permiso de escritura"},
    "test_real_r3_artifacts_real.py": {"test_artifacts_real_fake_quick": "módulo resource"},
    "test_security_f22_f23_f36_f40.py": {"test_descarga_escapa_comillas_y_usa_rfc5987": "comillas en el nombre de un archivo"},
    "test_c3_equipo.py": {"test_signature_skips_intact_files_and_detects_same_size_edits": "ctime: en Windows siempre se compara el contenido"},
    "test_harness06_lote1_2.py": {"test_f1_orden_igual_que_sorted_rglob": "orden que distingue mayúsculas"},
    "test_ad4_gp02_install_env.py": {t: "simula macOS y WSL con rutas POSIX" for t in (
        "test_rutas_de_configuracion_por_entorno_sin_mezclar", "test_el_plan_de_install_tx_indica_el_entorno_y_no_mezcla", "test_plan_env_usa_la_raiz_del_entorno_detectado")},
    "test_uib_entornos.py": {"test_no_instalado_trae_como_instalarlo_con_el_asistente": "instalación con Homebrew"},
    "test_pmn_desktop.py": {"test_pathsafe_roots_symlink_unicode_case": "simula Linux con rutas reales", "test_second_instance_args": "simula Linux con rutas reales"},
    "test_studio_cli.py": {"test_permissions_catalog": "el catálogo guardado es el de un equipo con aislamiento completo"},
}
PARCIAL = {
    "test_har_a08_cancelacion.py": {"test_run_command_corta_el_proceso_al_cancelar"},
    "test_windows_codex_power.py": {"test_python_code_actually_runs"},
    "test_run_command_assess_13.py": {"test_sigue_funcionando_un_comando_normal"},
    "test_a2_run_command_nativo.py": {"test_lo_legitimo_sigue_funcionando"},
    "test_pipeline.py": {"test_sandbox_hello_world", "test_sandbox_syntax_error", "test_sandbox_loop"},
    "test_instructions_commands.py": {"test_run_command_limites_de_tiempo_y_salida", "test_run_command_en_el_bucle_exige_aprobacion"},
    "test_integration_e2e.py": {"test_full_file_workflow_on_real_disk"},
    "test_robustness.py": {"test_builtin_run_command_gated"},
    "test_v10_pane_backend.py": {"test_windows_sin_pywinpty_lo_dice_en_vez_de_fallar"},
}


def _nombre(item) -> tuple[str, str]:
    return pathlib.Path(str(item.fspath)).name, getattr(item, "originalname", None) or item.name


def marcar(items) -> None:
    if os.name != "nt":
        return
    import pytest
    for it in items:
        archivo, prueba = _nombre(it)
        motivos = SOLO_POSIX.get(archivo, {})
        if motivo := motivos.get(prueba) or motivos.get("*"):
            it.add_marker(pytest.mark.skip(reason=f"no existe en Windows: {motivo}"))


def acepta_parcial(item) -> bool:
    archivo, prueba = _nombre(item)
    return os.name == "nt" and prueba in PARCIAL.get(archivo, ())


def textos_con_lf() -> None:
    """Los archivos de prueba que escribe la suite llevan «\\n» también en Windows. Solo si escribe la prueba: Andromeda no cambia."""
    if os.name != "nt":
        return
    aqui, original = str(pathlib.Path(__file__).parent), pathlib.Path.write_text

    @functools.wraps(original)
    def write_text(self, data, encoding=None, errors=None, newline=None):
        if newline is None and sys._getframe(1).f_code.co_filename.startswith(aqui):
            newline = "\n"
        return original(self, data, encoding=encoding, errors=errors, newline=newline)
    pathlib.Path.write_text = write_text
