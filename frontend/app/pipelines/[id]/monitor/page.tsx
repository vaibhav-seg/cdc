"use client"

import { useState, useEffect, useMemo } from "react"
import { useParams, useRouter } from "next/navigation"
import { Card } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { useAppSelector, useAppDispatch } from "@/lib/store/hooks"
import { fetchReplicationEvents, fetchMonitoringMetrics, addReplicationEvent, addMonitoringMetric } from "@/lib/store/slices/monitoringSlice"
import { fetchPipelines } from "@/lib/store/slices/pipelineSlice"
import { wsClient } from "@/lib/websocket/client"
import { formatDistanceToNow } from "date-fns"
import { Loader2, Activity, Database, AlertCircle, CheckCircle, RefreshCw, ArrowLeft, Eye, RotateCw } from "lucide-react"
import { apiClient } from "@/lib/api/client"
import { LineChart, Line, BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Legend } from "recharts"
import { PageHeader } from "@/components/ui/page-header"

export default function PipelineMonitorPage() {
  const params = useParams()
  const router = useRouter()
  const dispatch = useAppDispatch()
  const pipelineId = params?.id ? String(params.id) : null

  const { isAuthenticated, isLoading: authLoading } = useAppSelector((state) => state.auth)
  const { events, metrics, isLoading } = useAppSelector((state) => state.monitoring)
  const { pipelines, isLoading: pipelinesLoading } = useAppSelector((state) => state.pipelines)
  const [mounted, setMounted] = useState(false)
  const [currentPage, setCurrentPage] = useState(1)
  const itemsPerPage = 10
  const [retryingEventId, setRetryingEventId] = useState<string | null>(null)

  // Get current pipeline - handle both string and number IDs
  const pipeline = pipelines.find(p => String(p.id) === String(pipelineId))

  // Handle client-side mounting
  useEffect(() => {
    setMounted(true)
  }, [])

  // Redirect if not authenticated
  useEffect(() => {
    if (!authLoading && !isAuthenticated) {
      router.push("/auth/login")
    }
  }, [isAuthenticated, authLoading, router])

  // Fetch initial data and connect WebSocket
  useEffect(() => {
    if (!isAuthenticated || !pipelineId) return

    // Fetch pipelines first to ensure we have the pipeline data
    const numericId = isNaN(Number(pipelineId)) ? pipelineId : Number(pipelineId)

    const fetchData = async () => {
      await dispatch(fetchPipelines()).unwrap()

      // After pipelines are loaded, fetch events and metrics
      // Fetch all events (not just today's) to show past events
      dispatch(fetchReplicationEvents({ pipelineId: numericId, limit: 1000, todayOnly: false }))
      dispatch(fetchMonitoringMetrics({ pipelineId: numericId }))

      // Connect WebSocket and subscribe to this pipeline (only if not disabled)
      const disableWS = typeof window !== 'undefined'
        ? (window as any).__NEXT_DATA__?.env?.NEXT_PUBLIC_DISABLE_WS === 'true' 
          || process.env.NEXT_PUBLIC_DISABLE_WS === 'true'
        : process.env.NEXT_PUBLIC_DISABLE_WS === 'true';
      
      if (!disableWS) {
        wsClient.connect()
        wsClient.subscribePipeline(numericId)
      }
    }

    fetchData().catch(err => {
      console.error("Failed to fetch pipeline data:", err)
    })

    // Auto-refresh events every 5 seconds to show all events (including past)
    const interval = setInterval(() => {
      dispatch(fetchReplicationEvents({ pipelineId: numericId, limit: 1000, todayOnly: false }))
    }, 5000)

    // Cleanup: Unsubscribe and optionally disconnect when leaving page
    return () => {
      clearInterval(interval)
      if (pipelineId) {
        wsClient.unsubscribePipeline(numericId)
      }
    }
  }, [dispatch, isAuthenticated, pipelineId])

  // Filter events for this pipeline - handle both string and number IDs
  const eventsArray = Array.isArray(events) ? events : []
  const pipelineEvents = eventsArray.filter(e => {
    const eventPipelineId = String(e.pipeline_id || '')
    const currentPipelineId = String(pipelineId || '')
    return eventPipelineId === currentPipelineId
  })

  // Filter metrics for this pipeline - handle both string and number IDs
  const pipelineMetrics = metrics.filter(m => {
    const metricPipelineId = String(m.pipeline_id || '')
    const currentPipelineId = String(pipelineId || '')
    return metricPipelineId === currentPipelineId
  })

  // Prepare chart data
  const chartData = useMemo(() => {
    const last24Hours = pipelineEvents
      .filter(e => {
        if (!e.created_at) return false
        const eventTime = new Date(e.created_at)
        const now = new Date()
        return (now.getTime() - eventTime.getTime()) < 24 * 60 * 60 * 1000
      })
      .slice(-50) // Last 50 events

    return last24Hours.map((event, index) => ({
      time: new Date(event.created_at || '').toLocaleTimeString(),
      latency: event.latency_ms || 0,
      index,
    }))
  }, [pipelineEvents])

  // Event type distribution
  const eventDistribution = useMemo(() => {
    const distribution = {
      insert: 0,
      update: 0,
      delete: 0,
    }
    pipelineEvents.forEach(event => {
      const type = event.event_type?.toLowerCase() || 'insert'
      if (type in distribution) {
        distribution[type as keyof typeof distribution]++
      }
    })
    return Object.entries(distribution).map(([name, value]) => ({
      name: name.toUpperCase(),
      value,
    }))
  }, [pipelineEvents])

  if (!mounted || authLoading || pipelinesLoading) {
    return (
      <div className="flex items-center justify-center h-screen">
        <Loader2 className="w-6 h-6 animate-spin text-foreground-muted" />
        <span className="ml-2 text-foreground-muted">Loading pipeline...</span>
      </div>
    )
  }

  if (!pipeline && !pipelinesLoading) {
    return (
      <div className="p-6">
        <Button onClick={() => router.push("/pipelines")} variant="outline" className="mb-4">
          <ArrowLeft className="w-4 h-4 mr-2" />
          Back to Pipelines
        </Button>
        <Card className="p-6 bg-surface border-border">
          <div className="text-center py-8">
            <AlertCircle className="w-12 h-12 text-error mx-auto mb-4 opacity-50" />
            <h3 className="text-lg font-semibold text-foreground mb-2">Pipeline not found</h3>
            <p className="text-foreground-muted mb-4">
              The pipeline with ID "{pipelineId}" could not be found.
            </p>
            <Button onClick={() => router.push("/pipelines")} className="bg-primary hover:bg-primary/90">
              Go to Pipelines
            </Button>
          </div>
        </Card>
      </div>
    )
  }

  if (!pipeline) {
    return (
      <div className="flex items-center justify-center h-screen">
        <Loader2 className="w-6 h-6 animate-spin text-foreground-muted" />
        <span className="ml-2 text-foreground-muted">Loading...</span>
      </div>
    )
  }

  const successCount = pipelineEvents.filter(e => e.status === 'applied' || e.status === 'success').length
  const failedCount = pipelineEvents.filter(e => e.status === 'failed').length
  // Calculate average latency only from events that have been applied (have latency_ms > 0)
  const eventsWithLatency = pipelineEvents.filter(e => e.latency_ms != null && e.latency_ms !== undefined && e.latency_ms > 0)
  const avgLatency = eventsWithLatency.length > 0
    ? eventsWithLatency.reduce((sum, e) => sum + (e.latency_ms || 0), 0) / eventsWithLatency.length
    : 0

  return (
    <div className="p-6 space-y-6" suppressHydrationWarning>
      <div className="space-y-4">
        <Button onClick={() => router.push("/pipelines")} variant="outline">
          <ArrowLeft className="w-4 h-4 mr-2" />
          Back
        </Button>
        <PageHeader
          title={`${pipeline.name} - Monitor`}
          subtitle="Real-time CDC event monitoring"
          icon={Eye}
          action={
            <div className="flex items-center gap-2">
          <Badge className={wsClient.isConnected() ? "bg-success/20 text-success" : "bg-error/20 text-error"}>
            {wsClient.isConnected() ? (
              <>
                <Activity className="w-3 h-3 mr-1" />
                Connected
              </>
            ) : (
              <>
                <AlertCircle className="w-3 h-3 mr-1" />
                Disconnected
              </>
            )}
          </Badge>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              if (!pipelineId) return
              const numericId = isNaN(Number(pipelineId)) ? String(pipelineId) : Number(pipelineId)
              dispatch(fetchReplicationEvents({ pipelineId: numericId, limit: 1000 }))
              dispatch(fetchMonitoringMetrics({ pipelineId: numericId }))
            }}
            disabled={isLoading}
          >
            <RefreshCw className={`w-4 h-4 mr-2 ${isLoading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
            </div>
          }
        />
      </div>

      {/* Metrics Cards - Enhanced with gradients */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        <Card className="p-5 bg-gradient-to-br from-blue-500/10 to-blue-600/5 border-blue-500/20 shadow-lg hover:shadow-xl transition-all duration-300">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm font-medium text-foreground-muted mb-1">Total Events</p>
              <p className="text-3xl font-bold bg-gradient-to-r from-blue-400 to-blue-600 bg-clip-text text-transparent">{pipelineEvents.length}</p>
            </div>
            <div className="p-3 bg-blue-500/20 rounded-lg">
              <Database className="w-7 h-7 text-blue-400" />
            </div>
          </div>
        </Card>
        <Card className="p-5 bg-gradient-to-br from-green-500/10 to-green-600/5 border-green-500/20 shadow-lg hover:shadow-xl transition-all duration-300">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm font-medium text-foreground-muted mb-1">Success Rate</p>
              <p className="text-3xl font-bold bg-gradient-to-r from-green-400 to-green-600 bg-clip-text text-transparent">
                {pipelineEvents.length > 0
                  ? Math.round((successCount / pipelineEvents.length) * 100)
                  : 0}%
              </p>
            </div>
            <div className="p-3 bg-green-500/20 rounded-lg">
              <CheckCircle className="w-7 h-7 text-green-400" />
            </div>
          </div>
        </Card>
        <Card className="p-5 bg-gradient-to-br from-red-500/10 to-red-600/5 border-red-500/20 shadow-lg hover:shadow-xl transition-all duration-300">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm font-medium text-foreground-muted mb-1">Failed Events</p>
              <p className="text-3xl font-bold bg-gradient-to-r from-red-400 to-red-600 bg-clip-text text-transparent">{failedCount}</p>
            </div>
            <div className="p-3 bg-red-500/20 rounded-lg">
              <AlertCircle className="w-7 h-7 text-red-400" />
            </div>
          </div>
        </Card>
        <Card className="p-5 bg-gradient-to-br from-purple-500/10 to-purple-600/5 border-purple-500/20 shadow-lg hover:shadow-xl transition-all duration-300">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm font-medium text-foreground-muted mb-1">Avg Latency</p>
              <p className="text-3xl font-bold bg-gradient-to-r from-purple-400 to-purple-600 bg-clip-text text-transparent">
                {avgLatency > 0 ? `${avgLatency.toFixed(0)}ms` : 'N/A'}
              </p>
            </div>
            <div className="p-3 bg-purple-500/20 rounded-lg">
              <Activity className="w-7 h-7 text-purple-400" />
            </div>
          </div>
        </Card>
      </div>

      {/* Charts - Enhanced visibility */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <Card className="p-6 bg-surface border-border shadow-lg">
          <h3 className="text-lg font-bold text-foreground mb-4 flex items-center gap-2">
            <Activity className="w-5 h-5 text-teal-400" />
            Event Latency (24h)
          </h3>
          <ResponsiveContainer width="100%" height={300}>
            <LineChart data={chartData}>
              <CartesianGrid strokeDasharray="3 3" stroke="rgba(100, 116, 139, 0.2)" />
              <XAxis
                dataKey="time"
                stroke="rgb(148, 163, 184)"
                tick={{ fill: 'rgb(148, 163, 184)', fontSize: 13, fontWeight: '600' }}
                label={{ value: 'Time', position: 'insideBottom', offset: -5, fill: 'rgb(148, 163, 184)', fontSize: 13, fontWeight: '600' }}
              />
              <YAxis
                stroke="rgb(148, 163, 184)"
                tick={{ fill: 'rgb(148, 163, 184)', fontSize: 13, fontWeight: '600' }}
                label={{ value: 'Latency (ms)', angle: -90, position: 'insideLeft', fill: 'rgb(148, 163, 184)', fontSize: 13, fontWeight: '600' }}
              />
              <Tooltip
                contentStyle={{
                  backgroundColor: 'rgba(15, 23, 42, 0.95)',
                  border: '1px solid rgb(45, 212, 191)',
                  borderRadius: '8px',
                  color: 'rgb(45, 212, 191)',
                  boxShadow: '0 4px 6px -1px rgba(0, 0, 0, 0.1)'
                }}
                labelStyle={{ color: 'rgb(45, 212, 191)', fontWeight: 'bold', fontSize: '14px' }}
                itemStyle={{ color: 'rgb(45, 212, 191)', fontSize: '13px' }}
              />
              <Legend
                wrapperStyle={{ color: 'rgb(148, 163, 184)', fontWeight: '600' }}
              />
              <Line
                type="monotone"
                dataKey="latency"
                stroke="rgb(45, 212, 191)"
                strokeWidth={3}
                dot={{ fill: 'rgb(45, 212, 191)', r: 4 }}
                activeDot={{ r: 6, fill: 'rgb(20, 184, 166)' }}
                name="Latency (ms)"
              />
            </LineChart>
          </ResponsiveContainer>
        </Card>

        <Card className="p-6 bg-surface border-border shadow-lg">
          <h3 className="text-lg font-bold text-foreground mb-4 flex items-center gap-2">
            <Database className="w-5 h-5 text-blue-400" />
            Event Type Distribution
          </h3>
          <ResponsiveContainer width="100%" height={300}>
            <BarChart data={eventDistribution}>
              <CartesianGrid strokeDasharray="3 3" stroke="rgba(100, 116, 139, 0.2)" />
              <XAxis
                dataKey="name"
                stroke="rgb(148, 163, 184)"
                tick={{ fill: 'rgb(148, 163, 184)', fontSize: 13, fontWeight: '600' }}
                label={{ value: 'Event Type', position: 'insideBottom', offset: -5, fill: 'rgb(148, 163, 184)', fontSize: 13, fontWeight: '600' }}
              />
              <YAxis
                stroke="rgb(148, 163, 184)"
                tick={{ fill: 'rgb(148, 163, 184)', fontSize: 13, fontWeight: '600' }}
                label={{ value: 'Count', angle: -90, position: 'insideLeft', fill: 'rgb(148, 163, 184)', fontSize: 13, fontWeight: '600' }}
              />
              <Tooltip
                contentStyle={{
                  backgroundColor: 'rgba(15, 23, 42, 0.95)',
                  border: '1px solid rgb(59, 130, 246)',
                  borderRadius: '8px',
                  color: 'rgb(59, 130, 246)',
                  boxShadow: '0 4px 6px -1px rgba(0, 0, 0, 0.1)'
                }}
                labelStyle={{ color: 'rgb(59, 130, 246)', fontWeight: 'bold', fontSize: '14px' }}
                itemStyle={{ color: 'rgb(59, 130, 246)', fontSize: '13px' }}
              />
              <Bar
                dataKey="value"
                fill="url(#colorGradient)"
                radius={[8, 8, 0, 0]}
                label={{
                  position: 'top',
                  fill: 'rgb(148, 163, 184)',
                  fontSize: 13,
                  fontWeight: 'bold'
                }}
              >
                <defs>
                  <linearGradient id="colorGradient" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="rgb(59, 130, 246)" stopOpacity={0.8} />
                    <stop offset="100%" stopColor="rgb(37, 99, 235)" stopOpacity={0.6} />
                  </linearGradient>
                </defs>
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </Card>
      </div>

      {/* Recent Events Table - Enhanced */}
      <Card className="p-6 bg-surface border-border shadow-lg">
        <h3 className="text-lg font-bold text-foreground mb-4 flex items-center gap-2">
          <Activity className="w-5 h-5 text-teal-400" />
          Recent CDC Events
        </h3>
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead>
              <tr className="border-b-2 border-border/50">
                <th className="text-left p-3 text-sm font-bold text-foreground-muted uppercase tracking-wider">Time</th>
                <th className="text-left p-3 text-sm font-bold text-foreground-muted uppercase tracking-wider">Type</th>
                <th className="text-left p-3 text-sm font-bold text-foreground-muted uppercase tracking-wider">Table</th>
                <th className="text-left p-3 text-sm font-bold text-foreground-muted uppercase tracking-wider">LSN/Offset</th>
                <th className="text-left p-3 text-sm font-bold text-foreground-muted uppercase tracking-wider">Status</th>
                <th className="text-left p-3 text-sm font-bold text-foreground-muted uppercase tracking-wider">Latency</th>
                <th className="text-left p-3 text-sm font-bold text-foreground-muted uppercase tracking-wider">Error</th>
              </tr>
            </thead>
            <tbody>
              {/* Pagination Implementation */}
              {(() => {
                const totalPages = Math.ceil(pipelineEvents.length / itemsPerPage)
                const startIndex = (currentPage - 1) * itemsPerPage
                const endIndex = startIndex + itemsPerPage
                const currentEvents = pipelineEvents.slice(startIndex, endIndex)

                if (pipelineEvents.length === 0) {
                  return (
                    <tr>
                      <td colSpan={7}>
                        <div className="text-center py-12 text-foreground-muted">
                          <Database className="w-12 h-12 mx-auto mb-3 opacity-30" />
                          <p className="text-sm">No events yet. Events will appear here in real-time when CDC is active.</p>
                        </div>
                      </td>
                    </tr>
                  )
                }

                return (
                  <>
                    {currentEvents.map((event) => {
                      const isFailed = event.status === 'failed' || event.status === 'error'
                      const isCaptured = event.status === 'captured'
                      const isApplied = event.status === 'applied' || event.status === 'success'
                      
                      return (
                        <tr 
                          key={event.id} 
                          className={`border-b border-border/30 hover:bg-surface-hover/50 transition-colors duration-150 ${
                            isFailed ? 'bg-red-500/5 border-red-500/20' : 
                            isCaptured ? 'bg-blue-500/5 border-blue-500/10' : 
                            ''
                          }`}
                        >
                          <td className="p-3 text-sm font-medium text-foreground">
                            <div className="flex items-center gap-2">
                              {isCaptured && (
                                <div className="relative">
                                  <div className="w-2 h-2 bg-cyan-400 rounded-full animate-pulse" />
                                  <div className="absolute inset-0 w-2 h-2 bg-cyan-400/50 rounded-full animate-ping" />
                                </div>
                              )}
                              {event.created_at
                                ? formatDistanceToNow(new Date(event.created_at), { addSuffix: true })
                                : 'N/A'}
                            </div>
                          </td>
                          <td className="p-3">
                            <Badge
                              className={
                                event.event_type === 'insert'
                                  ? 'bg-green-500/20 text-green-400 border border-green-500/30 font-semibold'
                                  : event.event_type === 'update'
                                    ? 'bg-blue-500/20 text-blue-400 border border-blue-500/30 font-semibold'
                                    : 'bg-amber-500/20 text-amber-400 border border-amber-500/30 font-semibold'
                              }
                            >
                              {event.event_type?.toUpperCase() || 'UNKNOWN'}
                            </Badge>
                          </td>
                      <td className="p-3 text-sm font-medium text-foreground">{event.table_name || 'N/A'}</td>
                      <td className="p-3 text-sm font-mono">
                        {event.source_lsn ? (
                          <span className="text-cyan-400" title="PostgreSQL LSN">
                            LSN: {event.source_lsn}
                          </span>
                        ) : event.source_scn ? (
                          <span className="text-blue-400" title="Oracle SCN">
                            SCN: {event.source_scn}
                          </span>
                        ) : event.source_binlog_file ? (
                          <span className="text-green-400" title="MySQL Binlog">
                            {event.source_binlog_file}:{event.source_binlog_position}
                          </span>
                        ) : event.sql_server_lsn ? (
                          <span className="text-purple-400" title="SQL Server LSN">
                            LSN: {event.sql_server_lsn}
                          </span>
                        ) : (
                          <span className="text-foreground-muted">N/A</span>
                        )}
                      </td>
                      <td className="p-3">
                            <Badge
                              className={
                                isApplied
                                  ? 'bg-green-500/20 text-green-400 border border-green-500/30 font-semibold'
                                  : isFailed
                                    ? 'bg-red-500/20 text-red-400 border border-red-500/30 font-semibold animate-pulse'
                                    : 'bg-yellow-500/20 text-yellow-400 border border-yellow-500/30 font-semibold'
                              }
                            >
                              {isApplied && <CheckCircle className="w-3 h-3 mr-1" />}
                              {isFailed && <AlertCircle className="w-3 h-3 mr-1" />}
                              {isCaptured && <Activity className="w-3 h-3 mr-1 animate-pulse" />}
                              {event.status || 'pending'}
                            </Badge>
                          </td>
                          <td className="p-3 text-sm font-medium text-foreground">
                            {event.latency_ms ? (
                              <span className={event.latency_ms > 5000 ? 'text-warning' : 'text-foreground'}>
                                {event.latency_ms.toFixed(0)}ms
                              </span>
                            ) : 'N/A'}
                          </td>
                          <td className="p-3 text-xs max-w-xs">
                            {isFailed && event.error_message ? (
                              <div className="flex items-center gap-2">
                                <div className="group relative flex-1">
                                  <div className="flex items-center gap-1 text-red-400 cursor-help">
                                    <AlertCircle className="w-4 h-4 flex-shrink-0" />
                                    <span className="truncate">View Error</span>
                                  </div>
                                  <div className="absolute left-0 top-full mt-1 z-50 hidden group-hover:block">
                                    <div className="bg-red-950/95 border border-red-500/50 rounded-lg p-3 shadow-xl max-w-md">
                                      <div className="text-red-200 font-semibold mb-1 text-xs">Replication Failed</div>
                                      <div className="text-red-300 text-xs whitespace-pre-wrap break-words">
                                        {event.error_message.length > 200 
                                          ? event.error_message.substring(0, 200) + '...' 
                                          : event.error_message}
                                      </div>
                                      <div className="text-red-400/70 text-xs mt-2">
                                        {event.table_name} | {event.event_type}
                                      </div>
                                    </div>
                                  </div>
                                </div>
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  className="h-7 px-2 text-red-400 hover:text-red-300 hover:bg-red-500/10"
                                  onClick={async () => {
                                    if (!event.id) return
                                    setRetryingEventId(event.id)
                                    try {
                                      await apiClient.retryFailedEvent(event.id)
                                      // Refresh events
                                      if (pipelineId) {
                                        dispatch(fetchReplicationEvents({ 
                                          pipeline_id: pipelineId,
                                          limit: 1000 
                                        }))
                                      }
                                    } catch (error: any) {
                                      alert(`Failed to retry event: ${error.message || 'Unknown error'}`)
                                    } finally {
                                      setRetryingEventId(null)
                                    }
                                  }}
                                  disabled={retryingEventId === event.id}
                                  title="Retry this failed event"
                                >
                                  {retryingEventId === event.id ? (
                                    <Loader2 className="w-3 h-3 animate-spin" />
                                  ) : (
                                    <RotateCw className="w-3 h-3" />
                                  )}
                                </Button>
                              </div>
                            ) : isApplied ? (
                              <div className="flex items-center gap-1 text-green-400">
                                <CheckCircle className="w-4 h-4" />
                                <span>Success</span>
                              </div>
                            ) : isCaptured ? (
                              <div className="flex items-center gap-1 text-cyan-400">
                                <Activity className="w-4 h-4 animate-pulse" />
                                <span>Captured</span>
                              </div>
                            ) : (
                              <span className="text-foreground-muted">-</span>
                            )}
                          </td>
                        </tr>
                      )
                    })}
                  </>
                )
              })()}
            </tbody>
          </table>
          {/* Pagination Controls - Enhanced hover states */}
          {pipelineEvents.length > 0 && (
            <div className="flex items-center justify-between mt-6 border-t border-border/50 pt-4">
              <span className="text-sm font-medium text-foreground-muted">
                Showing <span className="text-foreground font-bold">{((currentPage - 1) * itemsPerPage) + 1}</span> to <span className="text-foreground font-bold">{Math.min(currentPage * itemsPerPage, pipelineEvents.length)}</span> of <span className="text-foreground font-bold">{pipelineEvents.length}</span> entries
              </span>
              <div className="flex items-center gap-3">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setCurrentPage(prev => Math.max(prev - 1, 1))}
                  disabled={currentPage === 1}
                  className="bg-transparent border-border hover:bg-teal-500/10 hover:border-teal-500/50 hover:text-teal-400 disabled:opacity-50 disabled:cursor-not-allowed transition-all duration-200 font-semibold"
                >
                  Previous
                </Button>
                <span className="text-sm font-bold text-foreground px-3 py-1 bg-surface-hover rounded-md">
                  Page {currentPage} of {Math.max(Math.ceil(pipelineEvents.length / itemsPerPage), 1)}
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setCurrentPage(prev => Math.min(prev + 1, Math.ceil(pipelineEvents.length / itemsPerPage)))}
                  disabled={currentPage === Math.ceil(pipelineEvents.length / itemsPerPage)}
                  className="bg-transparent border-border hover:bg-teal-500/10 hover:border-teal-500/50 hover:text-teal-400 disabled:opacity-50 disabled:cursor-not-allowed transition-all duration-200 font-semibold"
                >
                  Next
                </Button>
              </div>
            </div>
          )}
        </div>
      </Card>
    </div>
  )
}

