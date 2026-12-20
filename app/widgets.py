"""Tk-only typography, controls and a small landscape for the desktop window."""
from __future__ import annotations
import tkinter as tk
from tkinter import font as tkfont

PAPER = "#F2F4F0"
WHITE = "#FFFFFF"
INK = "#18352E"
MUTED = "#526C63"
SUBTLE = "#637870"
PINE = "#1B6352"
DEEP = "#164A3D"
MINT = "#E2F1E9"
FOG = "#F0F4F1"
LINE = "#DFE7E1"
GOLD = "#9C571D"
HONEY = "#FFF0D9"
TERRA = "#9B4B36"


def dispose(frame):
    """Destroy the Tk subtree in one call, then release Python-owned event commands.

    Calling Tk destroy for each mapped Win32 widget causes hundreds of synchronous
    native repaints on some setups. No bindings go on the shared root here.
    """
    def release(widget):
        for child in tuple(widget.children.values()):
            release(child)
        widget.children.clear()
        tk.Misc.destroy(widget)
    frame.tk.call("destroy", frame._w)
    frame.master.children.pop(frame._name, None)
    release(frame)


def font(px=14, bold=False, family="Microsoft YaHei UI"):
    return (family, -px, "bold" if bold else "normal")


def box(parent, bg=None, **kwargs):
    return tk.Frame(parent,bg=bg or parent.cget("bg"), bd=0, highlightthickness=0, **kwargs)


def label(parent, text="", *, px=14, bold=False, fg=INK, bg=None, family="Microsoft YaHei UI",
          **kwargs):
    return tk.Label(parent, text=text, fg=fg, bg=bg or parent.cget("bg"), font=font(px,bold,family),
                    anchor="w", justify="left", bd=0, padx=0, pady=0, **kwargs)


def line(parent, *, pady=0, padx=0):
    box(parent,LINE,height=1).pack(fill="x",pady=pady,padx=padx)


def short(value, n):
    return value if len(value)<=n else value[:n-1]+"…"


def pill(parent, text, *, bg=MINT, fg=PINE):
    outer=box(parent,bg)
    label(outer,text,px=12,bold=True,fg=fg).pack(padx=9,pady=4)
    return outer


def rounded(c, x,y,x2,y2,r, color, **opts):
    r=min(r, (x2-x)/2, (y2-y)/2)
    return c.create_polygon(x+r,y,x2-r,y,x2,y,x2,y+r,x2,y2-r,x2,y2,x2-r,y2,x+r,y2,
                            x,y2,x,y2-r,x,y+r,x,y,fill=color,outline="",smooth=True,
                            splinesteps=32,**opts)


class Button(tk.Canvas):
    styles = {
        "primary":(PINE,WHITE,DEEP), "soft":(MINT,PINE,"#CEE5D8"),
        "plain":(FOG,INK,"#E0EAE4"), "ghost":(None,MUTED,"#E9F0EB"),
        "warning":(HONEY,"#824414","#F8D9AD"), "red":("#FCF0ED",TERRA,"#F4DCD3"),
        "dark":(DEEP,WHITE,"#0F3F33"), "light":(WHITE,PINE,"#F6FBF8"),
        "tab":(WHITE,PINE,"#FCFFFE"), "disabled":(FOG,"#82928D",FOG),
    }
    def __init__(self, parent, text, command, *, style="plain", px=14,
                 height=36, width=None, padx=15, bold=True):
        self.fn=command
        self.title=text
        self.typ=style
        self.style_font=font(px,bold)
        self.bg_normal,self.fg,self.hover=self.styles[style]
        self.bg_normal=self.bg_normal or parent.cget("bg")
        if width is None:
            width=tkfont.Font(root=parent,font=self.style_font).measure(text)+2*padx
        super().__init__(parent,width=width,height=height,bg=parent.cget("bg"),
                         bd=0,highlightthickness=0,takefocus=style!="disabled",
                         cursor="hand2" if style!="disabled" else "")
        self.over=False
        self.bind("<Configure>",self.paint)
        self.bind("<Enter>",lambda e:self.highlight(True))
        self.bind("<Leave>",lambda e:self.highlight(False))
        self.bind("<FocusIn>",self.paint)
        self.bind("<FocusOut>",self.paint)
        self.bind("<ButtonRelease-1>",self.click)
        self.bind("<Return>",self.invoke)
        self.bind("<space>",self.invoke)

    def click(self, e):
        if 0<=e.x<self.winfo_width() and 0<=e.y<self.winfo_height():
            return self.invoke(e)

    def invoke(self, event=None):
        if self.typ!="disabled" and self.winfo_exists():
            self.fn()
        return "break"

    def highlight(self, on):
        self.over=on
        self.paint()

    def paint(self, event=None):
        w,h=self.winfo_width(),self.winfo_height()
        if min(w,h)<5:
            return
        self.delete("all")
        focus=self.focus_get()==self
        if focus:
            rounded(self,0,0,w,h,9,"#D78A3A")
        p=2 if focus else 0
        rounded(self,p,p,w-p,h-p,8,self.hover if self.over else self.bg_normal)
        self.create_text(w/2,h/2-1,fill=self.fg,font=self.style_font,text=self.title)


def logo(parent, size=40):
    c=tk.Canvas(parent,width=size,height=size,bd=0,highlightthickness=0,bg=parent.cget("bg"))
    rounded(c,0,0,size,size,12,PINE)
    c.create_oval(22,7,31,16,fill="#F9C270",outline="")
    c.create_polygon(7,28,16,14,22,22,26,18,34,28,fill="#FBFCF8",outline="")
    c.create_line(10,32,29,32,fill="#CCE5D5",width=2,capstyle="round")
    return c


class Landscape(tk.Canvas):
    """All shapes are drawn locally. The illustration contains no camera content."""
    def __init__(self,parent,card,height=192):
        self.warm=card.kind in {"phone","question","unknown","duration"}
        self.bg="#FBF0DC" if self.warm else "#E3F0E7"
        super().__init__(parent,height=height,width=100,bg=self.bg,bd=0,highlightthickness=0)
        self.card=card
        self.bind("<Configure>",self.paint)

    def paint(self, event=None):
        w,h=self.winfo_width(),self.winfo_height()
        if h<30 or w<100:
            return
        self.delete("all")
        span=min(w*.39,330)
        x=w-span
        k=h/200
        def points(data):
            return [n for u,v in data for n in (x+u*span,v*k)]
        def poly(pts,col,smooth=False):
            self.create_polygon(*points(pts),fill=col,outline="",smooth=smooth,splinesteps=40)
        def path(pts,col,th=1):
            self.create_line(*points(pts),fill=col,width=th,smooth=True,capstyle="round")
        def disc(u,v,r,col):
            xx=x+u*span
            yy=v*k
            r=r*k
            self.create_oval(xx-r,yy-r,xx+r,yy+r,fill=col,outline="")
        # Dawn on a quiet mountain lake.
        sky,cloud,far,mid,water,bank,shade=(
            ("#FFF6E5","#FFF9ED","#EFDCB9","#D2C5A0","#F7E4C1","#709082","#365E52")
            if self.warm else
            ("#EDF5E9","#FAFBED","#C6DDCE","#A3C7B5","#D1E7D9","#609680","#2A6656"))
        disc(.63,84,66,sky)
        disc(.63,84,44,"#F9D8A1" if not self.warm else "#FAD08C")
        disc(.63,84,36,"#F1AD62" if not self.warm else "#E79448")
        path([(.15,85),(.27,85),(.30,77),(.37,78),(.4,85),(.51,85)],cloud,3)
        path([(.69,54),(.78,54),(.82,50),(.88,52),(.90,54),(.97,54)],cloud,2)
        poly([(.07,152),(.25,113),(.33,116),(.55,98),(.69,108),(.82,93),(1,76),(1,181)],far)
        poly([(.16,145),(.42,116),(.58,130),(.69,117),(.77,114),(.91,92),(1,100),(1,170)],mid)
        poly([(.13,147),(1,139),(1,200),(-.05,200)],water)
        for y,a,b in [(153,.45,.62),(160,.35,.55),(166,.43,.60),(174,.28,.53),(180,.41,.62),(191,.35,.69)]:
            path([(a,y),(b,y)],cloud,2)
        poly([(.04,157),(.28,135),(.34,131),(.43,138),(.56,142),(.64,149),(.36,152)],bank)
        poly([(.53,161),(.67,149),(.75,147),(.86,131),(1,128),(1,166)],bank)
        poly([(.37,200),(.66,183),(.81,174),(.91,160),(1,157),(1,200)],shade)
        poly([(-.18,200),(.05,189),(.18,175),(.27,176),(.43,186),(.59,200)],bank)
        def tree(u,bottom,sz,col):
            xx=x+u*span
            y=bottom*k
            t=sz*k
            self.create_line(xx,y,xx,y-t,fill=col,width=1.5)
            for i in range(4):
                sy=y-t+i*t*.161
                width=t*(.068+i*.025)
                self.create_polygon(xx,sy,xx-width,sy+t*.36,xx,sy+t*.311,
                                    xx+width,sy+t*.36,fill=col,outline="")
        for u,y,sz in [(.75,156,25),(.8,154,38),(.84,156,27),(.91,152,52),(.98,157,41)]:
            tree(u,y,sz,bank)
        for u,y,sz in [(.73,187,28),(.805,188,59),(.875,185,43),(.948,188,85),(1.01,194,56)]:
            tree(u,y,sz,shade)
        for u,y,sz in [(.13,191,31),(.19,186,46),(.24,182,26)]:
            tree(u,y,sz,bank)
        for u,v,r in [(.26,53,.045),(.38,42,.033),(.39,65,.027)]:
            path([(u-r,v-3),(u-.007,v-2),(u,v+2),(u+.011,v-2),(u+r,v-4)],shade,1.5)
        # Text does not render on the artwork. Long notes are available in the notebook.
        c=self.card
        color=GOLD if self.warm else PINE
        tx=25
        label_w=min(180,len(c.tag)*14+24)
        rounded(self,tx,20,tx+label_w,46,13,"#FFFDF8" if self.warm else "#F9FCF8")
        self.create_text(tx+label_w/2,32,text=c.tag,fill=color,font=font(13,True))
        fit=max(200,int(x)-28)
        px=min(28,max(19,(fit-8)//max(len(c.title),1)))
        self.create_text(tx,54,anchor="nw",text=c.title,fill=INK,font=font(px,True))
        detail=c.detail
        px=15 if h>=180 else 14
        max_chars=max(20, (fit//px)*3-3)
        self.create_text(tx,99 if h>=180 else 92,anchor="nw",text=short(detail,max_chars),
                         fill="#3A574C",font=font(px),width=fit-3)
