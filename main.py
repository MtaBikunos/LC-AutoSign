# -*- coding: UTF-8 -*-

import requests
import json
import time
import random
import os
from datetime import datetime, timezone, timedelta
from requests.exceptions import RequestException
from collections import defaultdict

TOKEN_LIST = os.getenv('TOKEN_LIST', '')
SEND_KEY_LIST = os.getenv('SEND_KEY_LIST', '')

# 接口配置
url = 'https://m.jlc.com/api/activity/sign/signIn?source=3'
gold_bean_url = "https://m.jlc.com/api/appPlatform/center/assets/selectPersonalAssetsInfo"
seventh_day_url = "https://m.jlc.com/api/activity/sign/receiveVoucher"

# 周报接口
integral_info_url = "https://m.jlc.com/api/activity/front/getCustomerIntegral"
integral_record_url = "https://m.jlc.com/api/activity/front/getIntegralVoucherChangeRecord"
spu_list_url = "https://m.jlc.com/api/activity/vop/querySpuPageList"

BEIJING_TZ = timezone(timedelta(hours=8))
BACKPACK_TARGET = 1650
BACKPACK_CODES = {
    "SPU8F4": "电脑双肩包",
    "SPUJBZ": "多功能双肩包",
}


# ======== 工具函数 ========

def mask_account(account):
    """用于打印时隐藏部分账号信息"""
    if len(account) >= 4:
        return account[:2] + '****' + account[-2:]
    return '****'


def mask_json_customer_code(data):
    """递归地脱敏 JSON 中的 customerCode 字段"""
    if isinstance(data, dict):
        new_data = {}
        for k, v in data.items():
            if k == "customerCode" and isinstance(v, str):
                new_data[k] = v[:1] + "xxxxx" + v[-2:]
            else:
                new_data[k] = mask_json_customer_code(v)
        return new_data
    elif isinstance(data, list):
        return [mask_json_customer_code(i) for i in data]
    else:
        return data


# ======== 推送通知 ========

def send_msg_by_server(send_key, title, content):
    push_url = f'https://sctapi.ftqq.com/{send_key}.send'
    data = {
        'title': title,
        'desp': content
    }
    try:
        response = requests.post(push_url, data=data, timeout=15)
        response.raise_for_status()
        return response.json()
    except RequestException as e:
        print(f"❌ 推送请求异常: {str(e)}")
        return None
    except Exception as e:
        print(f"❌ 推送未知异常: {str(e)}")
        return None


# ======== 每周金豆播报 ========

def build_headers(access_token):
    return {
        'X-JLC-AccessToken': access_token,
        'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_2_1 like Mac OS X) '
                      'AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 Html5Plus/1.0 (Immersed/20) JlcMobileApp',
        'Content-Type': 'application/json',
    }


def is_digest_time():
    """每周一北京时间 12:00 的运行发送周报（UTC 周一 4 点，容忍延迟到 8 点前）"""
    now = datetime.now(timezone.utc)
    return now.weekday() == 0 and 4 <= now.hour < 8


def build_weekly_digest(access_token):
    headers = build_headers(access_token)

    # 金豆余额与到期日
    response = requests.get(integral_info_url, headers=headers, timeout=15)
    response.raise_for_status()
    info = response.json().get('data') or {}
    balance = info.get('integralVoucher')
    expire_time = info.get('expireTime')

    # 最近 7 天签到天数
    sign_days = 0
    try:
        response = requests.post(
            integral_record_url,
            headers=headers,
            json={'pageNum': 1, 'pageSize': 20},
            timeout=15,
        )
        response.raise_for_status()
        records = (response.json().get('data') or {}).get('data') or []
        now_bj = datetime.now(BEIJING_TZ)
        cutoff = (now_bj - timedelta(days=6)).date()
        signed_dates = set()
        for record in records:
            if not str(record.get('integralChangeType', '')).startswith('sign'):
                continue
            created = record.get('createTime') or ''
            try:
                created_at = datetime.fromisoformat(created.replace('Z', '+00:00')).astimezone(BEIJING_TZ)
            except ValueError:
                continue
            if created_at.date() >= cutoff:
                signed_dates.add(created_at.date())
        sign_days = len(signed_dates)
    except Exception as e:
        print(f"⚠️ 周报签到记录获取失败: {str(e)}")

    # 书包价格与库存
    backpacks = {}
    try:
        page = 1
        while page <= 9 and len(backpacks) < len(BACKPACK_CODES):
            response = requests.post(
                spu_list_url,
                headers=headers,
                json={'pageNum': page, 'pageSize': 20, 'classifyType': 1},
                timeout=15,
            )
            response.raise_for_status()
            payload = response.json().get('data') or {}
            rows = payload.get('data') or []
            for row in rows:
                if row.get('spuCode') in BACKPACK_CODES:
                    backpacks[row['spuCode']] = row
            total = payload.get('totalRows') or 0
            if page * 20 >= total:
                break
            page += 1
    except Exception as e:
        print(f"⚠️ 周报商品信息获取失败: {str(e)}")

    now_bj = datetime.now(BEIJING_TZ)
    if isinstance(balance, (int, float)) and float(balance).is_integer():
        balance_text = str(int(balance))
    else:
        balance_text = str(balance) if balance is not None else '未知'
    lines = [
        f"📊 金豆周报（{now_bj.month}月{now_bj.day}日）",
        f"当前金豆：{balance_text}",
    ]
    if balance is not None:
        lines.append(f"距离 {BACKPACK_TARGET} 金豆书包：还差 {max(0, BACKPACK_TARGET - int(balance))}")
    lines.append(f"最近 7 天签到：{sign_days}/7 天")
    for code, name in BACKPACK_CODES.items():
        row = backpacks.get(code)
        if row:
            lines.append(f"🎒 {row.get('spuTitle', name)}：{row.get('price')} 金豆，库存 {row.get('inventory')}")
    if expire_time:
        lines.append(f"⚠️ 当前金豆 {expire_time} 到期清零，记得使用")
    lines.append("—— 每周一自动播报")
    return "\n\n".join(lines)


# ======== 单个账号签到逻辑 ========

def sign_in(access_token, retries=3, backoff=10):
    headers = {
        'X-JLC-AccessToken': access_token,
        'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_2_1 like Mac OS X) '
                      'AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 Html5Plus/1.0 (Immersed/20) JlcMobileApp',
    }

    for attempt in range(1, retries + 1):
        try:
            # 1. 获取金豆信息（先获取，用于获取 customer_code）
            bean_response = requests.get(gold_bean_url, headers=headers, timeout=15)
            bean_response.raise_for_status()
            bean_result = bean_response.json()

            # 获取 customerCode
            customer_code = bean_result['data']['customerCode']
            integral_voucher = bean_result['data']['integralVoucher']

            # 2. 执行签到请求
            sign_response = requests.get(url, headers=headers, timeout=15)
            sign_response.raise_for_status()
            sign_result = sign_response.json()

            # 检查签到是否成功
            if not sign_result.get('success'):
                message = sign_result.get('message', '未知错误')
                if '已经签到' in message or '已签到' in message:
                    print(f"ℹ️ [账号{mask_account(customer_code)}] 今日已签到")
                    return None  # 今日已签到，不返回消息
                else:
                    print(f"❌ [账号{mask_account(customer_code)}] 签到失败 - {message}")
                    return f"❌ 账号({mask_account(customer_code)})：签到失败 - {message}"

            # 解析签到数据
            data = sign_result.get('data', {})

            # 安全地获取 gainNum 和 status
            gain_num = data.get('gainNum') if data else None
            status = data.get('status') if data else None

            # 处理签到结果
            if status and status > 0:
                if gain_num is not None and gain_num != 0:
                    print(f"✅ [账号{mask_account(customer_code)}] 今日签到成功")
                    return f"✅ 账号({mask_account(customer_code)})：获取{gain_num}个金豆，当前总数：{integral_voucher + gain_num}"
                else:
                    # 第七天特殊处理
                    seventh_response = requests.get(seventh_day_url, headers=headers, timeout=15)
                    seventh_response.raise_for_status()
                    seventh_result = seventh_response.json()

                    if seventh_result.get("success"):
                        print(f"🎉 [账号{mask_account(customer_code)}] 第七天签到成功")
                        return f"🎉 账号({mask_account(customer_code)})：第七天签到成功，当前金豆总数：{integral_voucher + 8}"
                    else:
                        error_msg = seventh_result.get('message', '未知错误')
                        print(f"⚠️ [账号{mask_account(customer_code)}] 第七天奖励领取失败 - {error_msg}")
                        return f"⚠️ 账号({mask_account(customer_code)})：第七天奖励领取失败 - {error_msg}"
            else:
                print(f"ℹ️ [账号{mask_account(customer_code)}] 今日已签到或签到失败")
                return None

        except RequestException as e:
            print(f"⚠️ [账号{mask_account(access_token)}] 第{attempt}次请求失败: {str(e)}")
            if attempt < retries:
                wait = backoff * attempt
                print(f"⏳ {wait} 秒后重试...")
                time.sleep(wait)
            else:
                print(f"❌ [账号{mask_account(access_token)}] 已重试 {retries} 次，放弃")
                return f"❌ 账号({mask_account(access_token)})：请求失败，已重试 {retries} 次 - {str(e)}"
        except KeyError as e:
            print(f"❌ [账号{mask_account(access_token)}] 数据解析失败: 缺少键 {str(e)}")
            return f"❌ 账号({mask_account(access_token)})：数据解析失败，缺少键 {str(e)}"
        except Exception as e:
            print(f"❌ [账号{mask_account(access_token)}] 未知错误: {str(e)}")
            return f"❌ 账号({mask_account(access_token)})：未知错误 - {str(e)}"


# ======== 主函数 ========

def main():
    # 从 GitHub Secrets 获取配置
    AccessTokenList = [token.strip() for token in TOKEN_LIST.split(',') if token.strip()]
    SendKeyList = [key.strip() for key in SEND_KEY_LIST.split(',') if key.strip()]

    # 检查配置是否为空
    if not AccessTokenList:
        print("❌ 请设置 TOKEN_LIST")
        return

    if not SendKeyList:
        print("❌ 请设置 SEND_KEY_LIST")
        return

    # 确保长度一致
    min_length = min(len(AccessTokenList), len(SendKeyList))
    AccessTokenList = AccessTokenList[:min_length]
    SendKeyList = SendKeyList[:min_length]

    print(f"🔧 共发现 {min_length} 个账号需要签到")

    # 按 SendKey 分组
    task_groups = defaultdict(list)
    for access_token, send_key in zip(AccessTokenList, SendKeyList):
        task_groups[send_key].append(access_token)

    print(f"📊 共分为 {len(task_groups)} 个通知组")

    # 顺序执行签到任务
    group_results = {}

    for send_key, tokens in task_groups.items():
        print(f"\n🚀 开始处理 SendKey: {send_key[:5]}... 的 {len(tokens)} 个账号")
        results = []

        for i, token in enumerate(tokens):
            print(f"📝 处理第 {i+1}/{len(tokens)} 个账号...")

            # 执行签到
            result = sign_in(token)
            if result is not None:
                results.append(result)

            # 如果不是最后一个账号，则等待随机时间
            if i < len(tokens) - 1:
                wait_time = random.randint(5, 15)
                print(f"⏳ 等待 {wait_time} 秒后处理下一个账号...")
                time.sleep(wait_time)

        group_results[send_key] = results

    # 每周一金豆周报
    if is_digest_time():
        print("\n🗓️ 周一金豆周报时间，开始生成...")
        for send_key, tokens in task_groups.items():
            if not tokens:
                continue
            try:
                digest = build_weekly_digest(tokens[0])
                response = send_msg_by_server(send_key, "嘉立创金豆周报", digest)
                if response and response.get('code') == 0:
                    print("✅ 金豆周报发送成功")
                else:
                    print("❌ 金豆周报发送失败")
            except Exception as e:
                print(f"❌ 金豆周报生成失败: {str(e)}")

    # 推送通知 - 有成功获取金豆或失败信息时发送
    print("\n📬 开始检查是否需要发送通知...")
    notification_sent = False

    for send_key, results in group_results.items():
        if results:
            content = "\n\n".join(results)
            print(f"📤 准备发送通知给 SendKey: {send_key[:5]}...")

            response = send_msg_by_server(send_key, "嘉立创签到汇总", content)

            if response and response.get('code') == 0:
                print(f"✅ 通知发送成功！消息ID: {response.get('data', {}).get('pushid', '')}")
                notification_sent = True
            else:
                error_msg = response.get('message') if response else '网络异常或推送服务无响应'
                print(f"❌ 通知发送失败！错误: {error_msg}")
        else:
            print(f"⏭️ SendKey: {send_key[:5]}... 组内无结果，跳过通知")

    if not notification_sent:
        print("ℹ️ 无通知需要发送")


# ======== 程序入口 ========

if __name__ == '__main__':
    print("🏁 嘉立创自动签到任务开始")
    main()
    print("🏁 任务执行完毕")
