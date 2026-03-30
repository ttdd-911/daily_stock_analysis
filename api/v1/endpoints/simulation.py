# -*- coding: utf-8 -*-
"""
===================================
历史模拟回测 API 端点
===================================
"""

import logging
from datetime import date, datetime
from typing import List, Optional

from fastapi import APIRouter, HTTPException, BackgroundTasks, Depends
from pydantic import BaseModel, Field

from src.config import get_config, Config
from src.core.simulation_pipeline import SimulationPipeline
from src.services.simulation_service import SimulationService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/simulation", tags=["simulation"])


# ==================== 请求/响应模型 ====================

class SimulationRequest(BaseModel):
    """模拟请求"""
    stocks: List[str] = Field(..., description="股票代码列表", min_length=1)
    start_date: Optional[str] = Field(None, description="开始日期 (YYYY-MM-DD)")
    end_date: Optional[str] = Field(None, description="结束日期 (YYYY-MM-DD)")
    delay_seconds: float = Field(1.0, description="每次分析间隔秒数", ge=0, le=10)


class SimulationResponse(BaseModel):
    """模拟响应"""
    simulation_batch_id: str
    status: str
    message: str


class SimulationStatusResponse(BaseModel):
    """模拟状态响应"""
    simulation_batch_id: str
    total_simulations: int
    success_count: int
    fail_count: int
    avg_sentiment_score: float
    advice_distribution: dict


class SimulationResultItem(BaseModel):
    """单条模拟结果"""
    id: int
    code: str
    name: Optional[str]
    simulated_date: str
    operation_advice: Optional[str]
    sentiment_score: Optional[int]
    trend_prediction: Optional[str]


# ==================== 后台任务 ====================

_simulation_tasks: dict = {}  # 批次ID -> 状态


def run_simulation_task(
    simulation_batch_id: str,
    stocks: List[str],
    start_date: date,
    end_date: date,
    delay_seconds: float
):
    """后台执行模拟任务"""
    global _simulation_tasks

    try:
        _simulation_tasks[simulation_batch_id] = {
            'status': 'running',
            'progress': 0,
            'message': '模拟进行中...'
        }

        pipeline = SimulationPipeline()
        result = pipeline.run_batch_simulation(
            stocks=stocks,
            start_date=start_date,
            end_date=end_date,
            delay_seconds=delay_seconds
        )

        _simulation_tasks[simulation_batch_id] = {
            'status': 'completed',
            'progress': 100,
            'message': f"完成 {result['success_count']} 次模拟",
            'result': result
        }

    except Exception as e:
        logger.error(f"模拟任务失败: {e}")
        _simulation_tasks[simulation_batch_id] = {
            'status': 'failed',
            'message': str(e)
        }


# ==================== API 端点 ====================

@router.post("/run", response_model=SimulationResponse)
async def run_simulation(
    request: SimulationRequest,
    background_tasks: BackgroundTasks
):
    """
    启动历史模拟回测（后台执行）

    - 模拟指定日期范围内每个交易日的分析
    - 数据隔离，确保 AI 不会看到"未来"数据
    - 结果存储到独立表
    """
    import uuid
    from datetime import timedelta

    simulation_batch_id = uuid.uuid4().hex

    # 解析日期
    end_date = (
        datetime.strptime(request.end_date, '%Y-%m-%d').date()
        if request.end_date else date.today()
    )
    start_date = (
        datetime.strptime(request.start_date, '%Y-%m-%d').date()
        if request.start_date else (end_date - timedelta(days=365))
    )

    # 启动后台任务
    background_tasks.add_task(
        run_simulation_task,
        simulation_batch_id,
        request.stocks,
        start_date,
        end_date,
        request.delay_seconds
    )

    return SimulationResponse(
        simulation_batch_id=simulation_batch_id,
        status="started",
        message=f"模拟任务已启动，批次ID: {simulation_batch_id}"
    )


@router.get("/status/{simulation_batch_id}")
async def get_simulation_status(simulation_batch_id: str):
    """
    查询模拟任务状态

    - running: 执行中
    - completed: 已完成
    - failed: 失败
    """
    global _simulation_tasks

    if simulation_batch_id in _simulation_tasks:
        return _simulation_tasks[simulation_batch_id]

    # 如果不在内存中，从数据库查询
    service = SimulationService()
    summary = service.get_simulation_summary(simulation_batch_id)

    if summary['total_simulations'] > 0:
        return {
            'status': 'completed',
            'progress': 100,
            'message': f"已完成 {summary['total_simulations']} 次模拟",
            'summary': summary
        }

    raise HTTPException(status_code=404, detail="模拟批次不存在")


@router.get("/results/{simulation_batch_id}")
async def get_simulation_results(
    simulation_batch_id: str,
    limit: int = 50,
    offset: int = 0
):
    """
    获取模拟结果列表
    """
    service = SimulationService()
    results = service.get_simulation_results(simulation_batch_id, limit=limit + offset)

    if not results and offset == 0:
        raise HTTPException(status_code=404, detail="模拟批次不存在")

    # 分页
    paginated = results[offset:offset + limit] if offset > 0 else results[:limit]

    return {
        'simulation_batch_id': simulation_batch_id,
        'total': len(results),
        'items': [
            SimulationResultItem(
                id=r.id,
                code=r.code,
                name=r.name,
                simulated_date=r.simulated_date.isoformat() if r.simulated_date else '',
                operation_advice=r.operation_advice,
                sentiment_score=r.sentiment_score,
                trend_prediction=r.trend_prediction
            )
            for r in paginated
        ]
    }


@router.get("/summary/{simulation_batch_id}")
async def get_simulation_summary(simulation_batch_id: str):
    """
    获取模拟汇总统计
    """
    service = SimulationService()
    summary = service.get_simulation_summary(simulation_batch_id)

    if summary['total_simulations'] == 0:
        raise HTTPException(status_code=404, detail="模拟批次不存在")

    return summary


@router.delete("/batch/{simulation_batch_id}")
async def clear_simulation_batch(simulation_batch_id: str):
    """
    清除模拟批次数据
    """
    service = SimulationService()
    count = service.clear_simulation_results(simulation_batch_id)

    return {
        'simulation_batch_id': simulation_batch_id,
        'deleted_count': count,
        'message': f"已清除 {count} 条模拟记录"
    }


@router.get("/list")
async def list_simulation_batches(limit: int = 20):
    """
    列出所有模拟批次
    """
    from src.storage import DatabaseManager, SimulationHistory
    from sqlalchemy import select, func

    db = DatabaseManager.get_instance()
    with db.get_session() as session:
        batches = session.execute(
            select(
                SimulationHistory.simulation_batch_id,
                func.count(SimulationHistory.id).label('count'),
                func.min(SimulationHistory.simulated_date).label('start_date'),
                func.max(SimulationHistory.simulated_date).label('end_date'),
                func.max(SimulationHistory.actual_created_at).label('created_at'),
            )
            .group_by(SimulationHistory.simulation_batch_id)
            .order_by(SimulationHistory.simulation_batch_id.desc())
            .limit(limit)
        ).all()

        return {
            'batches': [
                {
                    'simulation_batch_id': b.simulation_batch_id,
                    'count': b.count,
                    'start_date': b.start_date.isoformat() if b.start_date else None,
                    'end_date': b.end_date.isoformat() if b.end_date else None,
                    'created_at': b.created_at.isoformat() if b.created_at else None,
                }
                for b in batches
            ]
        }
