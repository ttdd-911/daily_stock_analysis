cd /mnt/zhangwei/daily_stock_analysis
python3 main.py  # 不带 --webui 参数，直接分析股票
# python3 main.py --webui # 带有webui参数，启动web服务
cd /mnt/zhangwei/daily_stock_analysis
python3 main.py --force-run

# 时间编辑：
crontab -e
# 查看定时任务列表
crontab -l
# 编辑定时任务
crontab -e
# 查看执行日志
tail -f /mnt/zhangwei/daily_stock_analysis/logs/cron_*.log

# 手动测试
cd /mnt/zhangwei/daily_stock_analysis && python3 main.py --force-run

# git
git config --global user.email "cxw15826721409@foxmail.com"
git config --global user.name "ttdd-911"

# 历史回测：
# 模拟过去一年的每个交易日
python3 simulation_cli.py --stocks 600519,000001

# 模拟指定日期范围
python3 simulation_cli.py --stocks HK2513 --start 2026-03-09 --end 2026-03-30

# 查看模拟结果
python3 simulation_cli.py --query-batch 1b0d032e473d4ba6b41239665f00f2a5

# 列出所有模拟批次
python3 simulation_cli.py --list-batches


# 启动模拟（后台执行）
curl -X POST http://localhost:8000/api/v1/simulation/run \
  -H "Content-Type: application/json" \
  -d '{"stocks": ["600519", "000001"]}'

# 查看状态
curl http://localhost:8000/api/v1/simulation/status/<batch_id>

# 获取结果
curl http://localhost:8000/api/v1/simulation/results/<batch_id>
