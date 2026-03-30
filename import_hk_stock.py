# -*- coding: utf-8 -*-
"""
通用股票数据导入脚本
支持 A 股、港股、美股
自动识别市场，自动选数据源
"""
import akshare as ak
import pandas as pd
from datetime import datetime
from src.storage import DatabaseManager

# pytdx 连接（懒加载）
_tdx_api = None


def _get_tdx_api():
    """获取 pytdx 连接（单例）"""
    global _tdx_api
    if _tdx_api is None:
        from pytdx.hq import TdxHq_API
        _tdx_api = TdxHq_API()
        _tdx_api.connect('119.147.212.81', 7709)
    return _tdx_api


def detect_market(code: str) -> str:
    """
    自动识别市场
    
    Args:
        code: 股票代码
        
    Returns:
        'a' - A股, 'hk' - 港股, 'us' - 美股
    """
    # A股：6位数字
    if code.isdigit() and len(code) == 6:
        return "a"
    # 港股：5位数字
    elif code.isdigit() and len(code) == 5:
        return "hk"
    # 美股：字母
    elif code.isalpha() and len(code) <= 5:
        return "us"
    else:
        raise ValueError(f"不支持的代码格式：{code}")


def get_stock_data(code: str, start_date: str, end_date: str, adjust: str = "qfq"):
    """
    统一获取 A股/港股/美股 历史 K 线
    
    Args:
        code: 股票代码
            A股：600036, 000001, 300750
            港股：00700, 02513, 09988
            美股：AAPL, TSLA, MSFT
        start_date: 开始日期，格式 "20240101"
        end_date: 结束日期，格式 "20250101"
        adjust: 复权方式 qfq / hfq / None（仅A股有效）
        
    Returns:
        DataFrame: columns=[date, code, market, open, high, low, close, volume]
    """
    market = detect_market(code)
    
    if market == "a":
        # A股：使用 akshare（pytdx 主要用于实时行情）
        df = ak.stock_zh_a_hist(symbol=code, period="daily", start_date=start_date,
                                end_date=end_date, adjust=adjust)
        df.rename(columns={
            "日期": "date", "开盘": "open", "收盘": "close",
            "最高": "high", "最低": "low", "成交量": "volume"
        }, inplace=True)
        df["code"] = code
        df["market"] = "a"
        
    elif market == "hk":
        # 港股
        df = ak.stock_hk_hist(symbol=code, period="daily", start_date=start_date, end_date=end_date)
        df.rename(columns={
            "日期": "date", "开盘": "open", "收盘": "close",
            "最高": "high", "最低": "low", "成交量": "volume"
        }, inplace=True)
        df["code"] = code
        df["market"] = "hk"
        
    elif market == "us":
        # 美股
        df = ak.stock_us_hist(symbol=code, period="daily", start_date=start_date, end_date=end_date)
        df.rename(columns={
            "日期": "date", "开盘": "open", "收盘": "close",
            "最高": "high", "最低": "low", "成交量": "volume"
        }, inplace=True)
        df["code"] = code
        df["market"] = "us"
    
    # 统一格式
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values("date").reset_index(drop=True)
    return df[["date", "code", "market", "open", "high", "low", "close", "volume"]]


def import_stock_data(code: str, start_date: str = None, end_date: str = None):
    """
    导入股票数据到数据库
    
    Args:
        code: 股票代码（自动识别市场）
        start_date: 开始日期，默认为一年前
        end_date: 结束日期，默认为今天
        
    Returns:
        bool: 是否成功
    """
    # 默认日期范围
    if end_date is None:
        end_date = datetime.now().strftime("%Y%m%d")
    if start_date is None:
        start_date = (datetime.now() - pd.Timedelta(days=365)).strftime("%Y%m%d")
    
    market = detect_market(code)
    market_name = {"a": "A股", "hk": "港股", "us": "美股"}[market]
    
    print(f"正在获取 {market_name} {code} 数据 ({start_date} ~ {end_date})...")
    
    try:
        df = get_stock_data(code, start_date, end_date)
        
        if df.empty:
            print(f"未获取到 {code} 的数据")
            return False
        
        print(f"获取成功！数据条数: {len(df)}")
        
        # 计算技术指标
        df['ma5'] = df['close'].rolling(5).mean()
        df['ma10'] = df['close'].rolling(10).mean()
        df['ma20'] = df['close'].rolling(20).mean()
        df['pct_chg'] = df['close'].pct_change() * 100
        df['amount'] = 0  # akshare 部分接口不返回成交额
        df['volume_ratio'] = df['volume'] / df['volume'].rolling(5).mean()
        df['data_source'] = 'akshare'
        
        # 保存到数据库
        db = DatabaseManager.get_instance()
        saved = db.save_daily_data(df, code, 'akshare')
        
        print(f"保存成功: {saved} 条")
        return True
        
    except Exception as e:
        print(f"导入失败: {e}")
        import traceback
        traceback.print_exc()
        return False


# 兼容旧函数名
def import_hk_stock(symbol: str):
    """兼容旧接口：导入港股数据"""
    return import_stock_data(symbol)

if __name__ == '__main__':
    import sys
    
    if len(sys.argv) < 2:
        print('通用股票数据导入工具')
        print('')
        print('用法: python import_hk_stock.py <股票代码> [开始日期] [结束日期]')
        print('')
        print('示例:')
        print('  # A股（6位数字）')
        print('  python import_hk_stock.py 600519')
        print('  python import_hk_stock.py 600519 20240101 20250101')
        print('')
        print('  # 港股（5位数字）')
        print('  python import_hk_stock.py 02513')
        print('  python import_hk_stock.py 00700 20240101 20250101')
        print('')
        print('  # 美股（字母）')
        print('  python import_hk_stock.py AAPL')
        print('  python import_hk_stock.py TSLA 20240101 20250101')
        sys.exit(1)
    
    code = sys.argv[1]
    start_date = sys.argv[2] if len(sys.argv) > 2 else None
    end_date = sys.argv[3] if len(sys.argv) > 3 else None
    
    import_stock_data(code, start_date, end_date)
