"use client"

import { useState, useEffect, useMemo, useRef } from "react"
import { BarChart, Bar, LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from "recharts"
import { Card } from "@/components/ui/card"
import { Activity, Database, AlertCircle, CheckCircle, Loader2 } from "lucide-react"
import { useAppSelector, useAppDispatch } from "@/lib/store/hooks"
import { fetchReplicationEvents, fetchMonitoringMetrics, addReplicationEvent, addMonitoringMetric } from "@/lib/store/slices/monitoringSlice"
import { fetchPipelines } from "@/lib/store/slices/pipelineSlice"
import { wsClient } from "@/lib/websocket/client"
import { formatDistanceToNow } from "date-fns"

export function DashboardOverview() {
  const dispatch = useAppDispatch()
  const { events, metrics, isLoading } = useAppSelector((state) => state.monitoring)
  const { pipelines } = useAppSelector((state) => state.pipelines)

  const [chartData, setChartData] = useState<any[]>([])
  const [dashboardMetrics, setDashboardMetrics] = useState({
    activePipelines: 0,
    totalTables: 0,
    errorRate: 0,
    dataQuality: 0,
  })

  // Request notification permission
  useEffect(() => {
    if (typeof window !== 'undefined' && 'Notification' in window && Notification.permission === 'default') {
      Notification.requestPermission()
    }
  }, [])

  // Fetch initial data (only once on mount)
  const hasFetchedRef = useRef(false)
  useEffect(() => {
    if (hasFetchedRef.current) return
    hasFetchedRef.current = true

    dispatch(fetchPipelines())
    dispatch(fetchReplicationEvents({ limit: 1000, todayOnly: true }))
  }, [dispatch])

  // Auto-refresh events every 5 seconds to show today's events
  useEffect(() => {
    const interval = setInterval(() => {
      dispatch(fetchReplicationEvents({ limit: 1000, todayOnly: true }))
    }, 5000) // Refresh every 5 seconds

    return () => clearInterval(interval)
  }, [dispatch])

  // Track previous pipeline IDs to prevent unnecessary re-subscriptions
  const prevPipelineIdsRef = useRef<string>('')

  // Subscribe to pipelines for real-time updates (only when pipeline IDs change)
  useEffect(() => {
    if (pipelines.length === 0) {
      return
    }

    const currentPipelineIds = pipelines
      .filter(p => p.id)
      .map(p => String(p.id))
      .sort()
      .join(',')

    // Only subscribe if pipeline IDs have changed
    if (currentPipelineIds !== prevPipelineIdsRef.current) {
      // Convert pipeline IDs properly - handle both numeric and MongoDB ObjectId strings
      const pipelineIds = pipelines
        .filter(p => p.id)
        .map(p => {
          const idStr = String(p.id)
          const numId = Number(p.id)
          // Use number if valid, otherwise use string (for MongoDB ObjectIds)
          return !isNaN(numId) && isFinite(numId) ? numId : idStr
        })
        .filter(id => id && id !== 'NaN' && id !== 'undefined') // Filter out invalid IDs

      // Unsubscribe from old pipelines
      if (prevPipelineIdsRef.current) {
        const prevIds = prevPipelineIdsRef.current.split(',').filter(Boolean)
        prevIds.forEach(id => {
          // Try to convert to number, but keep as string if it's an ObjectId
          const numId = Number(id)
          const pipelineId = !isNaN(numId) && isFinite(numId) ? numId : id
          if (!pipelineIds.includes(pipelineId)) {
            wsClient.unsubscribePipeline(pipelineId)
          }
        })
      }

      // Subscribe to new pipelines
      pipelineIds.forEach(pipelineId => {
        wsClient.subscribePipeline(pipelineId)
      })

      prevPipelineIdsRef.current = currentPipelineIds
    }

    return () => {
      // Cleanup subscriptions on unmount
      if (prevPipelineIdsRef.current) {
        const pipelineIds = prevPipelineIdsRef.current.split(',').filter(Boolean)
        pipelineIds.forEach(id => {
          // Try to convert to number, but keep as string if it's an ObjectId
          const numId = Number(id)
          const pipelineId = !isNaN(numId) && isFinite(numId) ? numId : id
          wsClient.unsubscribePipeline(pipelineId)
        })
      }
    }
  }, [pipelines]) // Keep pipelines dependency but use ref to prevent loops

  // Calculate dashboard metrics - memoized to prevent infinite loops
  const dashboardMetricsMemo = useMemo(() => {
    // Ensure events is an array
    const eventsArray = Array.isArray(events) ? events : []
    
    // Calculate active pipelines
    const activePipelines = Array.isArray(pipelines) ? pipelines.filter(p => p.status === 'active' || p.status === 'running').length : 0

    // Calculate total tables
    const totalTables = Array.isArray(pipelines) ? pipelines.reduce((sum, p) => sum + (p.table_mappings?.length || 0), 0) : 0

    // Calculate error rate
    const totalEvents = eventsArray.length
    const errorEvents = eventsArray.filter(e => e.status === 'failed' || e.status === 'error').length
    const errorRate = totalEvents > 0 ? (errorEvents / totalEvents) * 100 : 0

    // Calculate data quality (success rate)
    const successEvents = eventsArray.filter(e => e.status === 'applied' || e.status === 'success').length
    const dataQuality = totalEvents > 0 ? (successEvents / totalEvents) * 100 : 100

    return {
      activePipelines,
      totalTables,
      errorRate,
      dataQuality,
    }
  }, [pipelines.length, events.length]) // Use lengths instead of full arrays
  
  // Update dashboard metrics only when memoized value changes
  useEffect(() => {
    setDashboardMetrics(dashboardMetricsMemo)
  }, [dashboardMetricsMemo])

  // Process metrics for charts (last 24 hours, grouped by hour)
  // Memoize chart data calculation to prevent infinite loops
  const chartDataMemo = useMemo(() => {
    if (metrics.length === 0) {
      // If no metrics, create chart data from events
      const now = new Date()
      const hours = Array.from({ length: 24 }, (_, i) => {
        const hour = new Date(now.getTime() - (23 - i) * 60 * 60 * 1000)
        const hourStr = hour.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', hour12: false })
        return hourStr
      })

      // Ensure events is an array
      const eventsArray = Array.isArray(events) ? events : []
      
      const chartDataPoints = hours.map((time, idx) => {
        const hourStart = new Date(now.getTime() - (23 - idx) * 60 * 60 * 1000)
        const hourEnd = new Date(now.getTime() - (22 - idx) * 60 * 60 * 1000)

        const hourEvents = eventsArray.filter(e => {
          if (!e || !e.created_at) return false
          const eventTime = new Date(e.created_at)
          return eventTime >= hourStart && eventTime < hourEnd
        })

        const replicated = hourEvents.length
        const synced = hourEvents.filter(e => e.status === 'applied' || e.status === 'success').length
        const errors = hourEvents.filter(e => e.status === 'failed' || e.status === 'error').length

        return { time, replicated, synced, errors }
      })

      return chartDataPoints
    } else {
      // Use metrics data for charts
      const chartDataPoints = metrics.slice(-24).map(metric => {
        const date = new Date(metric.timestamp)
        const time = date.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', hour12: false })
        return {
          time,
          replicated: metric.total_events,
          synced: metric.total_events - metric.error_count,
          errors: metric.error_count,
        }
      })
      return chartDataPoints
    }
  }, [metrics.length, events.length]) // Use lengths instead of full arrays
  
  // Update chart data only when memoized value changes
  useEffect(() => {
    setChartData(chartDataMemo)
  }, [chartDataMemo])

  // Get recent pipeline activity from events
  const recentActivity = useMemo(() => {
    // Ensure events is an array
    const eventsArray = Array.isArray(events) ? events : []
    const recentEvents = eventsArray.slice(0, 10)
    const activityMap = new Map()

    recentEvents.forEach(event => {
      const pipeline = pipelines.find(p => String(p.id) === String(event.pipeline_id))
      if (pipeline && !activityMap.has(pipeline.id)) {
        activityMap.set(pipeline.id, {
          pipeline: pipeline.name,
          status: event.status === 'applied' || event.status === 'success' ? 'success' :
            event.status === 'failed' || event.status === 'error' ? 'error' : 'warning',
          time: formatDistanceToNow(new Date(event.created_at), { addSuffix: true }),
        })
      }
    })

    return Array.from(activityMap.values()).slice(0, 5)
  }, [events, pipelines])

  const metricsDisplay = [
    {
      label: "Active Pipelines",
      value: dashboardMetrics.activePipelines.toString(),
      change: `${pipelines.filter(p => p.status === 'active').length} active`,
      icon: Activity,
      gradient: "from-cyan-500/10 to-blue-600/5",
      borderColor: "border-cyan-500/20",
      iconBg: "bg-cyan-500/20",
      iconColor: "text-cyan-400",
      textGradient: "from-cyan-400 to-blue-500",
    },
    {
      label: "Total Tables",
      value: dashboardMetrics.totalTables.toString(),
      change: `${events.length} events today`,
      icon: Database,
      gradient: "from-emerald-500/10 to-green-600/5",
      borderColor: "border-emerald-500/20",
      iconBg: "bg-emerald-500/20",
      iconColor: "text-emerald-400",
      textGradient: "from-emerald-400 to-green-500",
    },
    {
      label: "Error Rate",
      value: dashboardMetrics.errorRate.toFixed(1) + "%",
      change: `${Array.isArray(events) ? events.filter(e => e.status === 'failed').length : 0} errors`,
      icon: AlertCircle,
      gradient: "from-amber-500/10 to-orange-600/5",
      borderColor: "border-amber-500/20",
      iconBg: "bg-amber-500/20",
      iconColor: "text-amber-400",
      textGradient: "from-amber-400 to-orange-500",
    },
    {
      label: "Data Quality",
      value: dashboardMetrics.dataQuality.toFixed(1) + "%",
      change: `${Array.isArray(events) ? events.filter(e => e.status === 'applied').length : 0} successful`,
      icon: CheckCircle,
      gradient: "from-green-500/10 to-emerald-600/5",
      borderColor: "border-green-500/20",
      iconBg: "bg-green-500/20",
      iconColor: "text-green-400",
      textGradient: "from-green-400 to-emerald-500",
    },
  ]

  return (
    <div className="space-y-6">
      {/* Metrics Grid - Enhanced with gradients and animations */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6">
        {metricsDisplay.map((metric) => {
          const Icon = metric.icon
          return (
            <Card
              key={metric.label}
              className={`p-6 bg-gradient-to-br ${metric.gradient} ${metric.borderColor} shadow-lg hover:shadow-2xl transition-all duration-300 hover:scale-105 group`}
            >
              <div className="flex items-start justify-between">
                <div className="flex-1">
                  <p className="text-sm font-semibold text-foreground-muted uppercase tracking-wide mb-2">{metric.label}</p>
                  <p className={`text-4xl font-extrabold bg-gradient-to-r ${metric.textGradient} bg-clip-text text-transparent mb-1`}>
                    {metric.value}
                  </p>
                  <p className="text-xs font-medium text-foreground-muted/80">{metric.change}</p>
                </div>
                <div className={`p-4 ${metric.iconBg} rounded-xl group-hover:scale-110 transition-transform duration-300`}>
                  <Icon className={`w-8 h-8 ${metric.iconColor}`} />
                </div>
              </div>
            </Card>
          )
        })}
      </div>

      {/* Charts - Enhanced visibility and styling */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <Card className="p-6 bg-surface border-border shadow-xl">
          <h3 className="text-xl font-bold text-foreground mb-6 flex items-center gap-2">
            <Activity className="w-6 h-6 text-cyan-400" />
            Replication Events (7d)
          </h3>
          <ResponsiveContainer width="100%" height={320}>
            <LineChart data={chartData}>
              <CartesianGrid strokeDasharray="3 3" stroke="rgba(100, 116, 139, 0.15)" />
              <XAxis
                dataKey="time"
                stroke="rgb(148, 163, 184)"
                tick={{ fill: 'rgb(148, 163, 184)', fontSize: 12, fontWeight: '600' }}
                label={{ value: 'Time', position: 'insideBottom', offset: -5, fill: 'rgb(148, 163, 184)', fontSize: 13, fontWeight: '600' }}
              />
              <YAxis
                stroke="rgb(148, 163, 184)"
                tick={{ fill: 'rgb(148, 163, 184)', fontSize: 12, fontWeight: '600' }}
                label={{ value: 'Events', angle: -90, position: 'insideLeft', fill: 'rgb(148, 163, 184)', fontSize: 13, fontWeight: '600' }}
              />
              <Tooltip
                contentStyle={{
                  backgroundColor: "rgba(15, 23, 42, 0.95)",
                  border: "1px solid rgb(6, 182, 212)",
                  borderRadius: "12px",
                  boxShadow: "0 10px 15px -3px rgba(0, 0, 0, 0.3)",
                  padding: "12px"
                }}
                labelStyle={{ color: 'rgb(6, 182, 212)', fontWeight: 'bold', fontSize: '14px' }}
                itemStyle={{ color: 'rgb(148, 163, 184)', fontSize: '13px' }}
              />
              <Line
                type="monotone"
                dataKey="replicated"
                stroke="rgb(6, 182, 212)"
                strokeWidth={3}
                dot={{ fill: "rgb(6, 182, 212)", r: 5, strokeWidth: 2, stroke: "rgb(8, 145, 178)" }}
                activeDot={{ r: 7, fill: "rgb(14, 165, 233)" }}
                name="Replicated"
              />
              <Line
                type="monotone"
                dataKey="synced"
                stroke="rgb(34, 211, 238)"
                strokeWidth={3}
                dot={{ fill: "rgb(34, 211, 238)", r: 5, strokeWidth: 2, stroke: "rgb(6, 182, 212)" }}
                activeDot={{ r: 7, fill: "rgb(103, 232, 249)" }}
                name="Synced"
              />
            </LineChart>
          </ResponsiveContainer>
        </Card>

        <Card className="p-6 bg-surface border-border shadow-xl">
          <h3 className="text-xl font-bold text-foreground mb-6 flex items-center gap-2">
            <AlertCircle className="w-6 h-6 text-red-400" />
            Error Distribution
          </h3>
          <ResponsiveContainer width="100%" height={320}>
            <BarChart data={chartData}>
              <CartesianGrid strokeDasharray="3 3" stroke="rgba(100, 116, 139, 0.15)" />
              <XAxis
                dataKey="time"
                stroke="rgb(148, 163, 184)"
                tick={{ fill: 'rgb(148, 163, 184)', fontSize: 12, fontWeight: '600' }}
                label={{ value: 'Time', position: 'insideBottom', offset: -5, fill: 'rgb(148, 163, 184)', fontSize: 13, fontWeight: '600' }}
              />
              <YAxis
                stroke="rgb(148, 163, 184)"
                tick={{ fill: 'rgb(148, 163, 184)', fontSize: 12, fontWeight: '600' }}
                label={{ value: 'Errors', angle: -90, position: 'insideLeft', fill: 'rgb(148, 163, 184)', fontSize: 13, fontWeight: '600' }}
              />
              <Tooltip
                contentStyle={{
                  backgroundColor: "rgba(15, 23, 42, 0.95)",
                  border: "1px solid rgb(239, 68, 68)",
                  borderRadius: "12px",
                  boxShadow: "0 10px 15px -3px rgba(0, 0, 0, 0.3)",
                  padding: "12px"
                }}
                labelStyle={{ color: 'rgb(239, 68, 68)', fontWeight: 'bold', fontSize: '14px' }}
                itemStyle={{ color: 'rgb(148, 163, 184)', fontSize: '13px' }}
              />
              <Bar
                dataKey="errors"
                fill="url(#errorGradient)"
                radius={[10, 10, 0, 0]}
                label={{
                  position: 'top',
                  fill: 'rgb(148, 163, 184)',
                  fontSize: 12,
                  fontWeight: 'bold'
                }}
              >
                <defs>
                  <linearGradient id="errorGradient" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="rgb(239, 68, 68)" stopOpacity={0.9} />
                    <stop offset="100%" stopColor="rgb(220, 38, 38)" stopOpacity={0.7} />
                  </linearGradient>
                </defs>
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </Card>
      </div>

      {/* Recent Activity - Enhanced */}
      <Card className="p-6 bg-surface border-border shadow-xl">
        <h3 className="text-xl font-bold text-foreground mb-6 flex items-center gap-2">
          <Database className="w-6 h-6 text-emerald-400" />
          Recent Pipeline Activity
        </h3>
        {isLoading && events.length === 0 ? (
          <div className="flex items-center justify-center py-12">
            <Loader2 className="w-8 h-8 animate-spin text-cyan-400" />
            <span className="ml-3 text-foreground-muted font-medium">Loading activity...</span>
          </div>
        ) : recentActivity.length > 0 ? (
          <div className="space-y-3">
            {recentActivity.map((activity, idx) => (
              <div
                key={idx}
                className="flex items-center justify-between py-3 px-4 rounded-lg border border-border/50 hover:bg-surface-hover/30 hover:border-border transition-all duration-200 group"
              >
                <div className="flex items-center gap-4">
                  <div
                    className={`w-3 h-3 rounded-full shadow-lg ${activity.status === "success" ? "bg-green-400 shadow-green-400/50" :
                        activity.status === "error" ? "bg-red-400 shadow-red-400/50" :
                          "bg-amber-400 shadow-amber-400/50"
                      } group-hover:scale-125 transition-transform duration-200`}
                  />
                  <span className="font-semibold text-foreground text-base">{activity.pipeline}</span>
                </div>
                <span className="text-sm font-medium text-foreground-muted">{activity.time}</span>
              </div>
            ))}
          </div>
        ) : (
          <div className="text-center py-12 text-foreground-muted">
            <Database className="w-16 h-16 mx-auto mb-4 opacity-20" />
            <p className="text-base font-medium">No recent activity. Events will appear here as they occur.</p>
          </div>
        )}
      </Card>
    </div>
  )
}
