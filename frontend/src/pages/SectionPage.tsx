export function SectionPage({ title, description }: { title: string; description: string }) {
  return (
    <section>
      <h1>{title}</h1>
      <div className="panel"><p>{description}</p></div>
    </section>
  );
}
