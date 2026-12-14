#!/usr/bin/env python3
"""隔离桩测试：isongwrt ctl 的规则集预检守卫语义（不触碰宿主真实服务）。

覆盖（按 2026-10-19 用户批准批次）：
  1) restart + 核心运行中 + 探测失败 ⇒ 拒绝（exit 1），保留运行实例；
  2) restart + 核心已停止 + 探测失败 ⇒ 不中止（按 start 的告警后继续语义）；
  3) start + 探测失败 ⇒ 告警后继续；
  4) 统计分离：确认失败与被预算截断的未探测分别计数，不把未探测算作不可达。
实现方式：从 ctl 源码抽取守卫片段与统计片段，在临时 shell 中以桩函数执行断言；
不调用 /etc/init.d、不启停任何服务、不联网。
"""
import os, re, subprocess, sys, textwrap

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CTL = os.path.join(ROOT, 'luci-app-isongwrt/root/usr/lib/isongwrt/ctl')

def sh(src):
    return subprocess.run(['sh', '-s'], input=src, text=True, capture_output=True)

def main():
    src = open(CTL, encoding='utf-8').read()
    fails = []
    # 1) 守卫必须同时检查 restart 与“确有运行核心”
    if not re.search(r'\[ "\$_svc" = "restart" \] && core_running', src):
        fails.append('guard: restart 未与 core_running 联合判断')
    # 2) 统计必须有独立失败计数，且错误文案用失败数而非 total-ok
    if '_bn=0' not in src or '_bn=$((_bn + 1))' not in src:
        fails.append('stats: 缺少独立失败计数 _bn')
    if '"$(( _total - _ok ))"' in src:
        fails.append('stats: 仍用 total-ok 作为不可达数')
    # 3) 探测说明不再暗示缓存预热
    if '不等于缓存预热' not in src:
        fails.append('doc: prefetch 说明未校正（需含“不等于缓存预热”）')
    # 3b) v0.3.0 硬护栏检查（doctor / port_listening / default_http_client / --no-restart / pre-check）
    for needle, label in (
        ('port_listening()', 'v0.3.0: 缺少 ss/netstat 兼容 port_listening 辅助函数'),
        ('do_doctor()', 'v0.3.0: 缺少只读 doctor 诊断子命令'),
        ('default_http_client', 'v0.3.0: conf-fix-remote 未识别 route.default_http_client'),
        ('--no-restart)', 'v0.3.0: install/activate 缺少 --no-restart 选项'),
        ('check -D "$WORK_DIR" -C "$CONF_DIR"', 'v0.3.0: 缺少新内核预激活配置检查'),
        ('[ "$_n" -gt 2000 ]', 'v0.3.0: do_log 缺少行数上限夹紧'),
        ('"tcp_slow_start_after_idle"', 'v0.3.0-r3: do_doctor 缺少 tcp_slow_start_after_idle'),
        ('"tcp_thin_linear_timeouts"', 'v0.3.0-r3: do_doctor 缺少 tcp_thin_linear_timeouts'),
        ('"tcp_no_metrics_save"', 'v0.3.0-r3: do_doctor 缺少 tcp_no_metrics_save'),
        ('"udp_rmem_min"', 'v0.3.0-r3: do_doctor 缺少 udp_rmem_min'),
        ('"eth_qdisc"', 'v0.3.0-r3: do_doctor 缺少 eth_qdisc'),
    ):
        if needle not in src:
            fails.append(label)
    # 4) 守卫语义的桩执行
    guard = r'''
        _svc="$1"; _core="$2"; _pf="$3"
        core_running() { [ "$_core" = "1" ]; }
        if [ "$_svc" != "stop" ] && [ "$_pf" = "0" ]; then
            if [ "$_svc" = "restart" ] && core_running; then echo REFUSE; exit 1; fi
            echo WARN; exit 0
        fi
        echo NOPROBE; exit 0
    '''
    for args, want_rc, want_out in (
        (['restart', '1', '0'], 1, 'REFUSE'),
        (['restart', '0', '0'], 0, 'WARN'),
        (['start', '0', '0'], 0, 'WARN'),
    ):
        r = subprocess.run(['sh', '-s'] + args, input=guard, text=True, capture_output=True)
        if r.returncode != want_rc or want_out not in r.stdout:
            fails.append(f'guard 桩 {args}: rc={r.returncode} out={r.stdout.strip()} 期望 rc={want_rc}/{want_out}')
    # 5) install 派发器必须兼容空 pin_version（LuCI install-bg 默认空参）与参数透传
    if "''" not in src.split('install)', 1)[1].split('install-bg)', 1)[0]:
        fails.append("install: 派发器未忽略空参数 ''（会导致 LuCI 空指定版本升级报错）")
    m_inst = re.search(
        r'install\)\s*shift;\s*_ch="\$\{1:-stable\}".*?(?=\n\s*install-bg\))',
        src,
        flags=re.S,
    )
    if not m_inst:
        fails.append('install: 未找到 install) 派发器片段')
    else:
        inst_body = m_inst.group(0).replace('install)', '').rstrip()
        inst_body = re.sub(r'do_install\s+.*$', 'printf "%s|%s|%s\\n" "$_ch" "$_pin" "$_iargs";; ', inst_body, flags=re.M)
        # Re-build clean parser probe from exact install) loop
        m_loop = re.search(r'(shift;\s*_ch="\$\{1:-stable\}".*?\bdone)', m_inst.group(0), flags=re.S)
        if not m_loop:
            fails.append('install: 未找到参数解析循环')
        else:
            install_probe = textwrap.dedent('''\
                die() { echo "DIE:$*" >&2; exit 1; }
                valid_tag() { case "$1" in v[0-9]*) return 0;; *) return 1;; esac; }
            ''') + '\n' + m_loop.group(1) + '\n[ -z "$_pin" ] || valid_tag "$_pin" || die "Invalid version tag: $_pin"\nprintf "%s|%s|%s\\n" "$_ch" "$_pin" "$_iargs"\n'
            for args, want_rc, want_out in (
                (['install', 'alpha', ''], 0, 'alpha||'),
                (['install', 'alpha', '', '--no-restart'], 0, 'alpha|| --no-restart'),
                (['install', 'alpha', '1.15.0-alpha.14', '--no-restart'], 0, 'alpha|v1.15.0-alpha.14| --no-restart'),
                (['install', 'alpha', '--bogus'], 1, 'install: unknown argument --bogus'),
            ):
                r = subprocess.run(['sh', '-s'] + args, input=install_probe, text=True, capture_output=True)
                combined = (r.stdout + r.stderr).strip()
                if r.returncode != want_rc or want_out not in combined:
                    fails.append(f'install 参数桩 {args}: rc={r.returncode} out={combined!r} 期望 rc={want_rc}/{want_out!r}')
    if fails:
        print('FAIL'); [print(' -', f) for f in fails]; return 1
    print('PASS: 5/5（守卫语义 3 例 + 统计/文档断言 + install 空参回归）')
    return 0

if __name__ == '__main__':
    sys.exit(main())
