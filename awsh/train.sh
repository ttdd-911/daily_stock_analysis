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
