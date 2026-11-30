---
type: project_knowledge
title: 会话日志规范：print 内容同步写入 session.log
created: '2026-11-19T00:00:00.000000+08:00'
updated: '2026-11-19T00:00:00.000000+08:00'
---
开发 PotatoCode 时，凡需要使用 print 的 .py 文件，应创建日志记录器 logger，将 print 输出的内容同步写入 session.log 会话日志文件，实现终端显示与日志落盘双写。