"""
PLC通信模块 - 西门子S7协议通信
使用python-snap7库实现与西门子S7-1500系列PLC的通信

PLC点位表（需根据实际项目配置修改）：
  DB100:
    DBD0    - 滑橇号 (DWORD)
    DBX4.0  - PLC请求写入信号 (BOOL)
    DBX5.0  - PLC写入成功反馈 (BOOL)
    DBX6.0  - PLC写入失败反馈 (BOOL)
    DBX7.0  - 异常标志 (BOOL)
  DB101:
    DBB0~253 - 程序号 (STRING[254])
  DB102:
    DBB0~253 - 底漆 (STRING[254])
  DB103:
    DBB0~253 - 色漆 (STRING[254])
  DB104:
    DBB0~253 - 清漆 (STRING[254])
  DB105:
    DBX0.0  - 系统写入完成信号 (BOOL)
"""

import time
import logging
from datetime import datetime

try:
    import snap7
    import snap7.util  # noqa: F401
    import snap7.client  # noqa: F401
except ImportError:
    snap7 = None


def snap7_available():
    """运行时检测 snap7 是否可用。

    用函数而非常量，避免出现"runserver 启动时还没装 snap7 → 装好后必须重启"
    这种坑：每次调用都尝试 import，已 import 过的会直接命中 sys.modules 缓存。
    """
    global snap7
    try:
        import snap7 as _s
        import snap7.util  # noqa: F401
        import snap7.client  # noqa: F401
        snap7 = _s
        return True
    except ImportError:
        return False


# 兼容老代码的"常量"语义：访问时实时检测
class _Snap7Flag:
    def __bool__(self):
        return snap7_available()
    def __repr__(self):
        return repr(bool(self))


SNAP7_AVAILABLE = _Snap7Flag()

from django.conf import settings

logger = logging.getLogger(__name__)

# 轮询超时配置（秒）
POLL_TIMEOUT = 5.0
POLL_INTERVAL = 0.2


def _settings_plc_config():
    """从 settings.PLC_CONFIG 读取兜底配置"""
    cfg = getattr(settings, 'PLC_CONFIG', {})
    return {
        'ip': cfg.get('IP', '192.168.0.1'),
        'rack': cfg.get('RACK', 0),
        'slot': cfg.get('SLOT', 1),
        'tcpport': cfg.get('PORT', 102),
    }


def _get_plc_config():
    """优先从 DB 单例 PLCConfig 读取，失败/无记录时回退到 settings"""
    try:
        from .models import PLCConfig
        obj = PLCConfig.get_solo()
        return {
            'ip': obj.ip,
            'rack': obj.rack,
            'slot': obj.slot,
            'tcpport': obj.port,
        }
    except Exception as e:
        logger.warning(f'读取 PLCConfig 失败，回退 settings: {e}')
        return _settings_plc_config()


def _get_address_config():
    """优先从 DB 读取点位地址表，失败时回退到默认表"""
    try:
        from .models import PLCConfig
        obj = PLCConfig.get_solo()
        if obj.address_config:
            return obj.address_config
    except Exception as e:
        logger.warning(f'读取 PLC 点位表失败，回退默认值: {e}')
    return PLCCommunicator.DEFAULT_ADDRESS_CONFIG


class PLCCommunicator:
    """PLC通信类"""

    DEFAULT_ADDRESS_CONFIG = {
        'skid_no':          {'db': 100, 'start': 0,  'len': 4},
        'request_signal':   {'db': 100, 'start': 4,  'len': 1},
        'feedback_success': {'db': 100, 'start': 5,  'len': 1},
        'feedback_fail':    {'db': 100, 'start': 6,  'len': 1},
        'error_flag':       {'db': 100, 'start': 7,  'len': 1},
        'program_no':       {'db': 101, 'start': 0,  'len': 254},
        'primer':           {'db': 102, 'start': 0,  'len': 254},
        'base_coat':        {'db': 103, 'start': 0,  'len': 254},
        'clear_coat':       {'db': 104, 'start': 0,  'len': 254},
        'write_complete':   {'db': 105, 'start': 0,  'len': 1},
    }

    def __init__(self, config=None, address_config=None):
        self.config = config or _get_plc_config()
        self.address_config = address_config or _get_address_config()
        self._client = None
        self.connected = False

    # ---- 连接管理 ----

    def connect(self):
        if not SNAP7_AVAILABLE:
            logger.error('snap7库未安装')
            return False
        try:
            if self.connected:
                return True
            self._client = snap7.client.Client()
            self._client.connect(
                self.config['ip'],
                self.config['rack'],
                self.config['slot'],
                self.config['tcpport'],
            )
            self.connected = True
            logger.info(f'PLC连接成功: {self.config["ip"]}')
            return True
        except Exception as e:
            logger.error(f'PLC连接失败: {e}')
            self.connected = False
            return False

    def disconnect(self):
        try:
            if self.connected and self._client:
                self._client.disconnect()
            self.connected = False
        except Exception as e:
            logger.error(f'断开PLC失败: {e}')

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *exc):
        self.disconnect()

    # ---- 底层读写 ----

    def _db_read(self, name):
        addr = self.address_config[name]
        return self._client.db_read(addr['db'], addr['start'], addr['len'])

    def _db_write(self, name, data):
        addr = self.address_config[name]
        self._client.db_write(addr['db'], addr['start'], data)

    def _read_bool(self, name):
        data = self._db_read(name)
        return snap7.util.get_bool(data, 0, 0)

    def _write_bool(self, name, value):
        data = bytearray(1)
        snap7.util.set_bool(data, 0, 0, value)
        self._db_write(name, data)

    def _write_string(self, name, value):
        # snap7 STRING：byte0=最大长度，byte1=实际长度，byte2~ 内容
        total_len = self.address_config[name]['len']
        max_payload = max(total_len - 2, 0)
        data = bytearray(total_len)
        raw = str(value).encode('utf-8')[:max_payload]
        if total_len >= 1:
            data[0] = max_payload
        if total_len >= 2:
            data[1] = len(raw)
        data[2:2 + len(raw)] = raw
        self._db_write(name, data)

    def _poll_signal(self, signal_name, expected=True, timeout=POLL_TIMEOUT):
        """轮询信号直到满足条件或超时"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                val = self._read_bool(signal_name)
                if val == expected:
                    return True
            except Exception:
                pass
            time.sleep(POLL_INTERVAL)
        return False

    # ---- 业务接口 ----

    def read_skid_no(self):
        """读取当前滑橇号"""
        if not SNAP7_AVAILABLE:
            return {'success': False, 'error': 'snap7库未安装'}
        try:
            if not self.connect():
                return {'success': False, 'error': 'PLC连接失败'}
            data = self._db_read('skid_no')
            skid_no = snap7.util.get_dword(data, 0)
            logger.info(f'读取滑橇号: {skid_no}')
            return {'success': True, 'skid_no': str(skid_no), 'timestamp': datetime.now()}
        except Exception as e:
            logger.error(f'读取滑橇号失败: {e}')
            return {'success': False, 'error': str(e)}

    def wait_for_request(self, timeout=POLL_TIMEOUT):
        """等待PLC请求信号"""
        if not SNAP7_AVAILABLE:
            return {'success': False, 'error': 'snap7库未安装'}
        try:
            if not self.connect():
                return {'success': False, 'error': 'PLC连接失败'}
            if self._poll_signal('request_signal', expected=True, timeout=timeout):
                return {'success': True}
            return {'success': False, 'error': '等待PLC请求信号超时'}
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def write_plan_data(self, skid_no, program_no, primer, base_coat, clear_coat):
        """
        写入计划数据到PLC，完整流程：
        1. 写入程序号、底漆、色漆、清漆
        2. 置位写入完成信号
        3. 等待PLC反馈
        4. 复位信号
        """
        if not SNAP7_AVAILABLE:
            return {'success': False, 'error': 'snap7库未安装'}

        try:
            if not self.connect():
                return {'success': False, 'error': 'PLC连接失败'}

            # 1. 写入数据
            self._write_string('program_no', program_no)
            self._write_string('primer', primer)
            self._write_string('base_coat', base_coat)
            self._write_string('clear_coat', clear_coat)

            # 2. 置位完成信号
            self._write_bool('write_complete', True)
            logger.info(f'写入PLC: 滑橇号={skid_no}, 程序号={program_no}')

            # 3. 等待PLC反馈
            start = time.time()
            while time.time() - start < POLL_TIMEOUT:
                try:
                    if self._read_bool('feedback_success'):
                        self._write_bool('write_complete', False)
                        logger.info(f'PLC反馈成功: 滑橇号={skid_no}')
                        return {'success': True, 'feedback': 'PLC写入成功', 'timestamp': datetime.now()}
                    if self._read_bool('feedback_fail'):
                        self._write_bool('write_complete', False)
                        logger.error(f'PLC反馈失败: 滑橇号={skid_no}')
                        return {'success': False, 'error': 'PLC返回写入失败'}
                except Exception:
                    pass
                time.sleep(POLL_INTERVAL)

            # 超时
            self._write_bool('write_complete', False)
            logger.warning(f'PLC反馈超时: 滑橇号={skid_no}')
            return {'success': False, 'error': '等待PLC反馈超时'}

        except Exception as e:
            logger.error(f'写入PLC失败: {e}')
            try:
                self._write_bool('write_complete', False)
            except Exception:
                pass
            return {'success': False, 'error': str(e)}

    def test_connection(self):
        """测试PLC连接（含延迟测量）"""
        if not SNAP7_AVAILABLE:
            return {'success': False, 'error': 'snap7库未安装，请安装: pip install python-snap7'}
        t0 = time.time()
        try:
            if self.connect():
                latency_ms = round((time.time() - t0) * 1000, 1)
                self.disconnect()
                return {
                    'success': True,
                    'message': f'PLC {self.config["ip"]} 连接正常',
                    'latency_ms': latency_ms,
                }
            return {'success': False, 'error': '连接失败'}
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def read_full_status(self):
        """一次性读取 PLC 所有关注信号 + 滑橇号 + 计划数据回显（用于诊断页）"""
        if not SNAP7_AVAILABLE:
            return {'success': False, 'error': 'snap7库未安装'}
        t0 = time.time()
        try:
            if not self.connect():
                return {'success': False, 'error': 'PLC连接失败'}

            # 滑橇号 (DWORD)
            data = self._db_read('skid_no')
            skid_no = snap7.util.get_dword(data, 0)

            # 各布尔信号
            signals = {}
            for name in ('request_signal', 'feedback_success', 'feedback_fail',
                         'error_flag', 'write_complete'):
                try:
                    signals[name] = self._read_bool(name)
                except Exception as e:
                    signals[name] = f'读取失败: {e}'

            # 程序号/底漆/色漆/清漆字符串回显（截短显示）
            data_strs = {}
            for name in ('program_no', 'primer', 'base_coat', 'clear_coat'):
                try:
                    raw = self._db_read(name)
                    # snap7 STRING：byte0=最大长度，byte1=实际长度，byte2~ 内容
                    actual_len = raw[1] if len(raw) > 1 else 0
                    data_strs[name] = bytes(raw[2:2 + actual_len]).decode('utf-8', errors='replace')
                except Exception as e:
                    data_strs[name] = f'读取失败: {e}'

            latency_ms = round((time.time() - t0) * 1000, 1)
            return {
                'success': True,
                'skid_no': str(skid_no),
                'signals': signals,
                'data': data_strs,
                'latency_ms': latency_ms,
                'timestamp': datetime.now().strftime('%H:%M:%S'),
            }
        except Exception as e:
            logger.exception('read_full_status 失败')
            return {'success': False, 'error': str(e)}


# ==================== 预留接口 ====================

class HostComputerInterface:
    """上位机通信接口 - 预留，后期网口通信"""

    def query_plans(self, params=None):
        """查询生产计划"""
        pass

    def dispatch_plan(self, plan_data):
        """下发计划"""
        pass

    def query_records(self, params=None):
        """查询生产记录"""
        pass

    def get_plc_status(self):
        """获取PLC状态"""
        pass


class ScannerInterface:
    """扫码枪通信接口 - 预留"""

    def start_scan(self):
        pass

    def get_scan_result(self):
        pass

    def stop_scan(self):
        pass
