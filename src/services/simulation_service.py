# -*- coding: utf-8 -*-
"""
===================================
历史模拟回测服务
===================================

职责：
1. 模拟历史日期的分析（数据隔离，避免未来数据泄露）
2. 批量模拟过去一年的每个交易日
3. 保存模拟结果到独立表（simulation_history）

关键设计：
- 数据隔离：所有数据查询严格截止到 simulated_date
- 独立存储：与实时分析完全隔离
"""

import logging
import uuid
from datetime import date, timedelta
from typing import List, Dict, Any, Optional

from sqlalchemy import and_, select, func

from src.config import get_config, Config
from src.storage import DatabaseManager, SimulationHistory, StockDaily
from src.core.trading_calendar import get_market_for_stock, is_market_open

logger = logging.getLogger(__name__)


class SimulationService:
    """
    历史模拟回测服务

    核心功能：
    1. 获取指定日期范围内的交易日列表
    2. 对每个交易日执行模拟分析
    3. 数据隔离，确保 AI 不会看到"未来"数据
    """

    def __init__(self, config: Optional[Config] = None):
        self.config = config or get_config()
        self.db = DatabaseManager.get_instance()

    def get_trading_days(
        self,
        start_date: date,
        end_date: date,
        market: str = "cn"
    ) -> List[date]:
        """
        获取指定日期范围内的交易日列表

        Args:
            start_date: 开始日期
            end_date: 结束日期
            market: 市场类型 (cn/hk/us)

        Returns:
            交易日列表
        """
        trading_days = []
        current = start_date

        while current <= end_date:
            if is_market_open(market, current):
                trading_days.append(current)
            current += timedelta(days=1)

        logger.info(f"获取交易日列表: {start_date} ~ {end_date}, 共 {len(trading_days)} 个交易日")
        return trading_days

    def get_isolated_context(
        self,
        code: str,
        simulated_date: date,
        lookback_days: int = 90
    ) -> Optional[Dict[str, Any]]:
        """
        获取隔离后的分析上下文（关键：数据隔离）

        核心原则：
        - 只获取 simulated_date 及之前的数据
        - 严格排除任何"未来"数据

        Args:
            code: 股票代码
            simulated_date: 模拟的分析日期
            lookback_days: 回看天数

        Returns:
            隔离后的上下文字典
        """
        try:
            start_date = simulated_date - timedelta(days=lookback_days)

            # 获取日线数据（严格截止到 simulated_date）
            with self.db.get_session() as session:
                bars = session.execute(
                    select(StockDaily)
                    .where(and_(
                        StockDaily.code == code,
                        StockDaily.date >= start_date,
                        StockDaily.date <= simulated_date  # 关键：<= 而非 <
                    ))
                    .order_by(StockDaily.date)
                ).scalars().all()

            if not bars:
                logger.warning(f"[{code}] 模拟日期 {simulated_date} 无数据")
                return None

            # 构建上下文
            latest_bar = bars[-1]
            prev_bar = bars[-2] if len(bars) >= 2 else None

            context = {
                'code': code,
                'date': simulated_date.isoformat(),
                'simulation_mode': True,
                'today': {
                    'date': latest_bar.date.isoformat(),
                    'open': latest_bar.open,
                    'high': latest_bar.high,
                    'low': latest_bar.low,
                    'close': latest_bar.close,
                    'volume': latest_bar.volume,
                    'amount': latest_bar.amount,
                    'pct_chg': latest_bar.pct_chg,
                    'ma5': latest_bar.ma5,
                    'ma10': latest_bar.ma10,
                    'ma20': latest_bar.ma20,
                },
                'bars_count': len(bars),  # 可用的历史数据条数
            }

            if prev_bar:
                context['yesterday'] = {
                    'date': prev_bar.date.isoformat(),
                    'close': prev_bar.close,
                    'volume': prev_bar.volume,
                }
                # 计算涨跌幅
                if prev_bar.close and prev_bar.close > 0:
                    context['price_change_ratio'] = round(
                        (latest_bar.close - prev_bar.close) / prev_bar.close * 100, 2
                    )
                # 计算量比
                if prev_bar.volume and prev_bar.volume > 0:
                    context['volume_change_ratio'] = round(
                        latest_bar.volume / prev_bar.volume, 2
                    )

            # MA 状态判断
            context['ma_status'] = self._compute_ma_status(
                latest_bar.close, latest_bar.ma5, latest_bar.ma10, latest_bar.ma20
            )

            return context

        except Exception as e:
            logger.error(f"[{code}] 获取隔离上下文失败: {e}")
            return None

    @staticmethod
    def _compute_ma_status(close: float, ma5: float, ma10: float, ma20: float) -> str:
        """计算均线形态"""
        close = close or 0
        ma5 = ma5 or 0
        ma10 = ma10 or 0
        ma20 = ma20 or 0

        if close > ma5 > ma10 > ma20 > 0:
            return "多头排列"
        elif close < ma5 < ma10 < ma20 and ma20 > 0:
            return "空头排列"
        elif close > ma5 and ma5 > ma10:
            return "短期向好"
        elif close < ma5 and ma5 < ma10:
            return "短期走弱"
        else:
            return "震荡整理"

    def save_simulation_result(
        self,
        *,
        simulation_batch_id: str,
        code: str,
        name: Optional[str],
        simulated_date: date,
        raw_result: Dict[str, Any],
        context_snapshot: Dict[str, Any],
        llm_model: Optional[str] = None,
    ) -> Optional[int]:
        """
        保存模拟分析结果

        Args:
            simulation_batch_id: 模拟批次 ID
            code: 股票代码
            name: 股票名称
            simulated_date: 模拟日期
            raw_result: AI 分析结果
            context_snapshot: 上下文快照
            llm_model: 使用的模型

        Returns:
            记录 ID 或 None
        """
        try:
            import json

            # 提取关键字段
            sentiment_score = raw_result.get('sentiment_score', 50)
            operation_advice = raw_result.get('operation_advice', '观望')
            trend_prediction = raw_result.get('trend_prediction', '未知')
            analysis_summary = raw_result.get('analysis_summary', '')

            # 提取狙击点位
            dashboard = raw_result.get('dashboard', {})
            sniper_points = dashboard.get('sniper_points', {}) if isinstance(dashboard, dict) else {}
            ideal_buy = sniper_points.get('ideal_buy')
            secondary_buy = sniper_points.get('secondary_buy')
            stop_loss = raw_result.get('stop_loss') or sniper_points.get('stop_loss')
            take_profit = raw_result.get('take_profit') or sniper_points.get('take_profit')

            record = SimulationHistory(
                simulation_batch_id=simulation_batch_id,
                code=code,
                name=name,
                simulated_date=simulated_date,
                sentiment_score=sentiment_score if isinstance(sentiment_score, int) else 50,
                operation_advice=str(operation_advice)[:20] if operation_advice else '观望',
                trend_prediction=str(trend_prediction)[:50] if trend_prediction else '未知',
                analysis_summary=str(analysis_summary) if analysis_summary else None,
                raw_result=json.dumps(raw_result, ensure_ascii=False, default=str),
                context_snapshot=json.dumps(context_snapshot, ensure_ascii=False, default=str),
                ideal_buy=float(ideal_buy) if ideal_buy else None,
                secondary_buy=float(secondary_buy) if secondary_buy else None,
                stop_loss=float(stop_loss) if stop_loss else None,
                take_profit=float(take_profit) if take_profit else None,
                simulation_mode='historical',
                llm_model=llm_model,
            )

            with self.db.get_session() as session:
                session.add(record)
                session.commit()
                record_id = record.id

            logger.debug(f"[{code}] 模拟结果已保存: {simulated_date}, ID={record_id}")
            return record_id

        except Exception as e:
            logger.error(f"[{code}] 保存模拟结果失败: {e}")
            return None

    def get_simulation_results(
        self,
        simulation_batch_id: str,
        limit: int = 100
    ) -> List[SimulationHistory]:
        """
        获取模拟批次的结果列表

        Args:
            simulation_batch_id: 模拟批次 ID
            limit: 最大返回数量

        Returns:
            SimulationHistory 列表
        """
        with self.db.get_session() as session:
            results = session.execute(
                select(SimulationHistory)
                .where(SimulationHistory.simulation_batch_id == simulation_batch_id)
                .order_by(SimulationHistory.simulated_date)
                .limit(limit)
            ).scalars().all()
            return list(results)

    def get_simulation_summary(self, simulation_batch_id: str) -> Dict[str, Any]:
        """
        获取模拟批次的汇总统计

        Args:
            simulation_batch_id: 模拟批次 ID

        Returns:
            汇总统计字典
        """
        with self.db.get_session() as session:
            # 总数
            total = session.execute(
                select(func.count(SimulationHistory.id))
                .where(SimulationHistory.simulation_batch_id == simulation_batch_id)
            ).scalar() or 0

            # 按操作建议统计
            advice_counts = session.execute(
                select(
                    SimulationHistory.operation_advice,
                    func.count(SimulationHistory.id)
                )
                .where(SimulationHistory.simulation_batch_id == simulation_batch_id)
                .group_by(SimulationHistory.operation_advice)
            ).all()

            # 平均情感分数
            avg_sentiment = session.execute(
                select(func.avg(SimulationHistory.sentiment_score))
                .where(SimulationHistory.simulation_batch_id == simulation_batch_id)
            ).scalar() or 0

            return {
                'simulation_batch_id': simulation_batch_id,
                'total_simulations': total,
                'advice_distribution': {row[0]: row[1] for row in advice_counts},
                'avg_sentiment_score': round(float(avg_sentiment), 2),
            }

    def clear_simulation_results(self, simulation_batch_id: str) -> int:
        """
        清除指定批次的模拟结果

        Args:
            simulation_batch_id: 模拟批次 ID

        Returns:
            删除的记录数
        """
        from sqlalchemy import delete

        with self.db.get_session() as session:
            result = session.execute(
                delete(SimulationHistory)
                .where(SimulationHistory.simulation_batch_id == simulation_batch_id)
            )
            session.commit()
            return result.rowcount or 0
