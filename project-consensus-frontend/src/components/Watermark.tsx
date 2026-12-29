export default function Watermark() {
  const year = new Date().getFullYear();
  return (
    <div
      aria-hidden="true"
      className="pointer-events-none mx-auto w-fit py-3 lg:fixed lg:bottom-3 lg:left-20 lg:z-30 lg:py-0 select-none text-[12px] text-foreground/40"
    >
      © {year} polyu.life
    </div>
  );
}


