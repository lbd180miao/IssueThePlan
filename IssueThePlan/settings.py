"""
Django settings for IssueThePlan project.
涂装线生产计划系统
"""

from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = 'django-insecure-j_2mmvy_+@9#9vex+7yr^pa8$q9t^s6um5gcv$l%mq5f!y%+jm'
DEBUG = True
ALLOWED_HOSTS = ['*']

INSTALLED_APPS = [
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'orders',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'IssueThePlan.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'IssueThePlan.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.mysql',
        'NAME': 'issue_the_plan',
        'USER': 'root',
        'PASSWORD': '123456',
        'HOST': 'localhost',
        'PORT': '3306',
        'OPTIONS': {
            'charset': 'utf8mb4',
        },
    }
}

LANGUAGE_CODE = 'zh-hans'
TIME_ZONE = 'Asia/Shanghai'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# 日志配置
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '[{asctime}] {levelname} {name} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'file': {
            'level': 'INFO',
            'class': 'logging.FileHandler',
            'filename': BASE_DIR / 'logs' / 'app.log',
            'formatter': 'verbose',
            'encoding': 'utf-8',
        },
    },
    'loggers': {
        'orders': {
            'handlers': ['file'],
            'level': 'INFO',
        },
    },
}

# PLC通信配置
PLC_CONFIG = {
    'IP': '192.168.0.1',
    'RACK': 0,
    'SLOT': 1,
    'PORT': 102,
}

# 空橇 / 粘尘撬等"非喷涂"滑橇的保留程序号
# 行业惯例：999=空橇（直接放行不喷涂），998=粘尘撬，997=净化橇
# 现场如需调整，改这里再跑 `python manage.py seed_empty_skid_mappings` 即可
EMPTY_SKID_TEMPLATES = {
    '空橇':   {'product_code': '999', 'program_no': '999',
              'primer': '0', 'base_coat': '0', 'clear_coat': '0'},
    '粘尘撬': {'product_code': '998', 'program_no': '998',
              'primer': '0', 'base_coat': '0', 'clear_coat': '0'},
    '净化橇': {'product_code': '997', 'program_no': '997',
              'primer': '0', 'base_coat': '0', 'clear_coat': '0'},
}

# 兼容现场错别字：撬/橇通用，导入时统一规范化为左侧 key
EMPTY_SKID_ALIASES = {
    '空撬': '空橇',
    '空橇': '空橇',
    '粘尘橇': '粘尘撬',
    '粘尘撬': '粘尘撬',
    '净化橇': '净化橇',
    '净化撬': '净化橇',
}
