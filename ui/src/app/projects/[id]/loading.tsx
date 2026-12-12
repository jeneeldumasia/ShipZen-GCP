export default function Loading() {
  return (
    <div className="space-y-6 animate-pulse">
      <div className="flex items-center justify-between">
        <div className="space-y-2">
          <div className="h-8 w-64 bg-canvas-raised rounded"></div>
          <div className="h-4 w-32 bg-canvas-raised/60 rounded"></div>
        </div>
        <div className="h-10 w-40 bg-canvas-raised rounded"></div>
      </div>
      <div className="flex gap-4 border-b border-canvas-border pb-2">
        <div className="h-8 w-24 bg-canvas-raised rounded"></div>
        <div className="h-8 w-24 bg-canvas-raised rounded"></div>
      </div>
      <div className="space-y-4 mt-6">
        {[...Array(5)].map((_, i) => (
          <div key={i} className="h-16 bg-canvas-raised/60 rounded-xl border border-canvas-border"></div>
        ))}
      </div>
    </div>
  );
}
