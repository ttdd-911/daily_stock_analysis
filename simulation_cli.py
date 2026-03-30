#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
===================================
历史模拟回测命令行入口
===================================

使用方法：
    # 模拟过去一年
    python simulation_cli.py --stocks 600519,000001

    # 模拟指定日期范围
    python simulation_cli.py --stocks 600519 --start 2024-01-01 --end 2024-06-30

    # 查看模拟结果
    python simulation_cli.py --query-batch <batch_id>
"""

import argparse
import json
import logging
import sys
from datetime import date, datetime
from typing import List

# 确保项目根目录在 path 中
sys.path.insert(0, '.')

from src.config import get_config
from src.core.simulation_pipeline import SimulationPipeline
from src.services.simulation_service import SimulationService

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def parse_date(value: str) -> date:
    """解析日期字符串"""
    return datetime.strptime(value, '%Y-%m-%d').date()


def main():
    parser = argparse.ArgumentParser(
        description='历史模拟回测工具',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例：
    # 模拟过去一年
    python simulation_cli.py --stocks 600519,000001

    # 模拟指定日期范围
    python simulation_cli.py --stocks 600519 --start 2024-01-01 --end 2024-06-30

    # 查看模拟结果
    python simulation_cli.py --query-batch <batch_id>

    # 清除模拟结果
    python simulation_cli.py --clear-batch <batch_id>
        """
    )

    parser.add_argument(
        '--stocks',
        type=str,
        help='股票代码列表（逗号分隔），如: 600519,000001'
    )
    parser.add_argument(
        '--start',
        type=str,
        help='开始日期 (YYYY-MM-DD)，默认一年前'
    )
    parser.add_argument(
        '--end',
        type=str,
        help='结束日期 (YYYY-MM-DD)，默认今天'
    )
    parser.add_argument(
        '--delay',
        type=float,
        default=1.0,
        help='每次分析间隔秒数（避免 LLM 限流），默认 1.0'
    )
    parser.add_argument(
        '--query-batch',
        type=str,
        help='查询指定批次的模拟结果'
    )
    parser.add_argument(
        '--clear-batch',
        type=str,
        help='清除指定批次的模拟结果'
    )
    parser.add_argument(
        '--list-batches',
        action='store_true',
        help='列出所有模拟批次'
    )

    args = parser.parse_args()

    # 查询模式
    if args.query_batch:
        service = SimulationService()
        summary = service.get_simulation_summary(args.query_batch)
        results = service.get_simulation_results(args.query_batch, limit=20)

        print(f"\n===== 模拟批次汇总 =====")
        print(json.dumps(summary, indent=2, ensure_ascii=False))

        print(f"\n===== 最近 20 条结果 =====")
        for r in results:
            print(f"  {r.simulated_date} | {r.code} | {r.operation_advice} | 评分: {r.sentiment_score}")
        return

    # 清除模式
    if args.clear_batch:
        service = SimulationService()
        count = service.clear_simulation_results(args.clear_batch)
        print(f"已清除批次 {args.clear_batch} 的 {count} 条记录")
        return

    # 列出批次模式
    if args.list_batches:
        from src.storage import DatabaseManager, SimulationHistory
        from sqlalchemy import select, func, distinct

        db = DatabaseManager.get_instance()
        with db.get_session() as session:
            batches = session.execute(
                select(
                    SimulationHistory.simulation_batch_id,
                    func.count(SimulationHistory.id).label('count'),
                    func.min(SimulationHistory.simulated_date).label('start_date'),
                    func.max(SimulationHistory.simulated_date).label('end_date'),
                )
                .group_by(SimulationHistory.simulation_batch_id)
                .order_by(SimulationHistory.simulation_batch_id.desc())
                .limit(20)
            ).all()

            print(f"\n===== 最近 20 个模拟批次 =====")
            for b in batches:
                print(f"  {b.simulation_batch_id} | {b.count} 条 | {b.start_date} ~ {b.end_date}")
        return

    # 运行模拟模式
    if not args.stocks:
        parser.error("请指定 --stocks 参数")

    stocks = [s.strip().upper() for s in args.stocks.split(',') if s.strip()]

    if not stocks:
        parser.error("股票列表为空")

    # 解析日期
    end_date = parse_date(args.end) if args.end else date.today()
    start_date = parse_date(args.start) if args.start else (end_date - __import__('datetime').timedelta(days=365))

    print(f"\n===== 开始历史模拟回测 =====")
    print(f"股票列表: {stocks}")
    print(f"日期范围: {start_date} ~ {end_date}")
    print(f"分析间隔: {args.delay} 秒")

    # 确认执行
    try:
        confirm = input("\n确认开始模拟？(y/N): ")
        if confirm.lower() != 'y':
            print("已取消")
            return
    except EOFError:
        # 非交互模式，直接执行
        pass

    # 执行模拟
    pipeline = SimulationPipeline()
    result = pipeline.run_batch_simulation(
        stocks=stocks,
        start_date=start_date,
        end_date=end_date,
        delay_seconds=args.delay
    )

    print(f"\n===== 模拟完成 =====")
    print(f"批次 ID: {result['simulation_batch_id']}")
    print(f"总次数: {result['total_simulations']}")
    print(f"成功: {result['success_count']}, 失败: {result['fail_count']}")
    print(f"\n查看详细结果: python simulation_cli.py --query-batch {result['simulation_batch_id']}")


if __name__ == '__main__':
    main()
