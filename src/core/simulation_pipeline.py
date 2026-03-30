# -*- coding: utf-8 -*-
"""
===================================
历史模拟分析流水线
===================================

职责：
1. 执行历史模拟分析（数据隔离）
2. 调用 AI 进行分析（模拟"当时"的决策）
3. 保存模拟结果

关键设计：
- 严格数据隔离：所有查询截止到 simulated_date
- 独立上下文构建：不依赖实时数据源
- LLM 提示词约束：明确告知 AI "今天是 X 日期"
"""

import logging
import time
import uuid
from datetime import date, timedelta
from typing import List, Dict, Any, Optional

from src.config import get_config, Config
from src.storage import DatabaseManager
from src.services.simulation_service import SimulationService
from src.core.trading_calendar import get_market_for_stock, is_market_open
from src.analyzer import GeminiAnalyzer

logger = logging.getLogger(__name__)


class SimulationPipeline:
    """
    历史模拟分析流水线

    核心功能：
    1. 批量模拟过去一年的每个交易日
    2. 数据隔离，确保 AI 不会看到"未来"数据
    3. 结果存储到独立表
    """

    def __init__(self, config: Optional[Config] = None):
        self.config = config or get_config()
        self.db = DatabaseManager.get_instance()
        self.simulation_service = SimulationService(self.config)
        self.analyzer = GeminiAnalyzer(config=self.config)

    def run_single_simulation(
        self,
        code: str,
        simulated_date: date,
        simulation_batch_id: str
    ) -> Optional[Dict[str, Any]]:
        """
        执行单次模拟分析

        Args:
            code: 股票代码
            simulated_date: 模拟日期
            simulation_batch_id: 模拟批次 ID

        Returns:
            模拟结果字典或 None
        """
        try:
            # Step 1: 获取隔离的上下文（关键：数据隔离）
            context = self.simulation_service.get_isolated_context(
                code=code,
                simulated_date=simulated_date,
                lookback_days=90
            )

            if not context:
                logger.warning(f"[{code}] 跳过 {simulated_date}：无足够历史数据")
                return None

            # Step 2: 添加模拟约束提示
            context['simulation_mode'] = True
            context['simulation_date'] = simulated_date.isoformat()
            context['simulation_prompt_hint'] = (
                f"假设今天是 {simulated_date.strftime('%Y年%m月%d日')}，"
                f"你只能看到截止到这一天的历史数据。"
                f"请基于当时的行情给出投资建议。"
            )

            # Step 3: 调用 AI 分析
            # 注意：这里不传入 news_context，因为历史新闻获取较复杂
            # 如需历史新闻，可扩展 get_isolated_context 方法
            result = self.analyzer.analyze(context, news_context=None)

            if not result or not result.success:
                logger.warning(f"[{code}] 模拟分析失败: {simulated_date}")
                return None

            # Step 4: 保存模拟结果
            raw_result = result.to_dict() if hasattr(result, 'to_dict') else {}

            self.simulation_service.save_simulation_result(
                simulation_batch_id=simulation_batch_id,
                code=code,
                name=result.name if hasattr(result, 'name') else None,
                simulated_date=simulated_date,
                raw_result=raw_result,
                context_snapshot=context,
                llm_model=self.config.litellm_model,
            )

            return {
                'code': code,
                'simulated_date': simulated_date.isoformat(),
                'operation_advice': result.operation_advice,
                'sentiment_score': result.sentiment_score,
                'success': True,
            }

        except Exception as e:
            logger.error(f"[{code}] 模拟分析异常: {simulated_date}, {e}")
            return None

    def run_batch_simulation(
        self,
        stocks: List[str],
        start_date: date,
        end_date: date,
        delay_seconds: float = 1.0
    ) -> Dict[str, Any]:
        """
        批量模拟分析（过去一年的每个交易日）

        Args:
            stocks: 股票代码列表
            start_date: 开始日期
            end_date: 结束日期
            delay_seconds: 每次分析间隔（秒），避免 LLM 限流

        Returns:
            汇总结果
        """
        simulation_batch_id = uuid.uuid4().hex
        logger.info(f"开始批量模拟: 批次ID={simulation_batch_id}")
        logger.info(f"股票列表: {stocks}")
        logger.info(f"日期范围: {start_date} ~ {end_date}")

        results = []
        total_simulations = 0
        success_count = 0
        fail_count = 0

        for code in stocks:
            market = get_market_for_stock(code) or 'cn'
            trading_days = self.simulation_service.get_trading_days(
                start_date=start_date,
                end_date=end_date,
                market=market
            )

            logger.info(f"[{code}] 将模拟 {len(trading_days)} 个交易日")

            for simulated_date in trading_days:
                total_simulations += 1

                result = self.run_single_simulation(
                    code=code,
                    simulated_date=simulated_date,
                    simulation_batch_id=simulation_batch_id
                )

                if result:
                    results.append(result)
                    success_count += 1
                else:
                    fail_count += 1

                # 间隔控制（避免 LLM 限流）
                if delay_seconds > 0:
                    time.sleep(delay_seconds)

                # 每 10 次打印进度
                if total_simulations % 10 == 0:
                    logger.info(f"进度: {total_simulations} 次, 成功 {success_count}, 失败 {fail_count}")

        # 汇总统计
        summary = self.simulation_service.get_simulation_summary(simulation_batch_id)

        logger.info(f"===== 批量模拟完成 =====")
        logger.info(f"批次ID: {simulation_batch_id}")
        logger.info(f"总模拟次数: {total_simulations}")
        logger.info(f"成功: {success_count}, 失败: {fail_count}")

        return {
            'simulation_batch_id': simulation_batch_id,
            'total_simulations': total_simulations,
            'success_count': success_count,
            'fail_count': fail_count,
            'results': results,
            'summary': summary,
        }

    def run_year_simulation(
        self,
        stocks: List[str],
        delay_seconds: float = 1.0
    ) -> Dict[str, Any]:
        """
        模拟过去一年的每个交易日（便捷方法）

        Args:
            stocks: 股票代码列表
            delay_seconds: 每次分析间隔

        Returns:
            汇总结果
        """
        end_date = date.today()
        start_date = end_date - timedelta(days=365)

        return self.run_batch_simulation(
            stocks=stocks,
            start_date=start_date,
            end_date=end_date,
            delay_seconds=delay_seconds
        )
