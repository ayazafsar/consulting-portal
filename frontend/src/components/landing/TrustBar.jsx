import { useEffect, useRef, useState } from "react";
import { animate, useInView } from "framer-motion";
import { Quote, Star } from "lucide-react";
import { api } from "../../lib/api";
import { Reveal, SectionHeading } from "../Reveal";

const FALLBACK_METRICS = [
  { value: 500, suffix: "+", label: "Clients Guided" },
  { value: 98, suffix: "%", label: "Admission Success" },
  { value: 15, suffix: "+", label: "Destination Countries" },
  { value: 2.5, prefix: "$", suffix: "M+", label: "Scholarships Secured", decimals: 1 },
];

function Counter({ metric }) {
  const ref = useRef(null);
  const inView = useInView(ref, { once: true, margin: "-40px" });
  const [val, setVal] = useState(0);

  useEffect(() => {
    if (!inView) return;
    const controls = animate(0, metric.value, {
      duration: 1.8,
      ease: [0.22, 1, 0.36, 1],
      onUpdate: (v) => setVal(metric.decimals ? Number(v.toFixed(metric.decimals)) : Math.round(v)),
    });
    return () => controls.stop();
  }, [inView, metric]);

  return (
    <span ref={ref} className="font-display text-4xl font-extrabold tracking-tight text-forest-deep sm:text-5xl">
      {metric.prefix || ""}
      {val}
      <span className="text-gold-dark">{metric.suffix || ""}</span>
    </span>
  );
}

export function TrustBar() {
  const [metrics, setMetrics] = useState(FALLBACK_METRICS);
  const [testimonials, setTestimonials] = useState([]);

  useEffect(() => {
    api.get("/content/site").then((r) => {
      if (r.data?.metrics?.length) setMetrics(r.data.metrics);
    }).catch(() => {});
    api.get("/content/testimonials").then((r) => setTestimonials(r.data || [])).catch(() => {});
  }, []);

  return (
    <section id="trust" data-testid="trust-section" className="bg-bone py-20 lg:py-28">
      <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
        <SectionHeading
          center
          chapter={["00", "Proof"]}
          title={
            <>
              Results our clients can{" "}
              <em className="font-editorial font-medium italic text-gold-dark">point to.</em>
            </>
          }
        />

        <div className="mt-14 grid grid-cols-2 gap-x-6 gap-y-10 lg:grid-cols-4" data-testid="metrics-grid">
          {metrics.map((m, i) => (
            <Reveal key={m.label} delay={i * 0.08} className="text-center">
              <Counter metric={m} />
              <p className="mt-2.5 font-mono text-[10px] uppercase tracking-[0.22em] text-muted-foreground">
                {m.label}
              </p>
            </Reveal>
          ))}
        </div>

        <div className="mt-20 grid gap-6 md:grid-cols-3" data-testid="testimonials-grid">
          {testimonials.map((t, i) => (
            <Reveal key={t.id || t.name} delay={i * 0.1}>
              <figure
                data-testid={`testimonial-card-${i}`}
                className="group relative h-full rounded-3xl border border-border bg-white p-7 transition-[transform,box-shadow,border-color] duration-300 hover:-translate-y-1.5 hover:border-gold/40 hover:shadow-[0_20px_50px_rgba(10,41,30,0.1)]"
              >
                <Quote className="h-7 w-7 text-gold/50 transition-colors duration-300 group-hover:text-gold" />
                <blockquote className="mt-4 font-editorial text-[17px] italic leading-relaxed text-forest-deep">
                  “{t.quote}”
                </blockquote>
                <figcaption className="mt-6 flex items-center justify-between border-t border-border pt-5">
                  <div>
                    <p className="font-display text-sm font-bold text-forest-deep">{t.name}</p>
                    <p className="mt-0.5 text-xs text-muted-foreground">{t.role}</p>
                  </div>
                  <div className="flex gap-0.5">
                    {[...Array(5)].map((_, s) => (
                      <Star key={s} className="h-3 w-3 fill-gold text-gold" />
                    ))}
                  </div>
                </figcaption>
              </figure>
            </Reveal>
          ))}
        </div>
      </div>
    </section>
  );
}
