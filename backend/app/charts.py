"""Headless, thread-safe Matplotlib rendering. No chart data is persisted."""
import io
import threading
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
LOCK = threading.Lock()

def render_chart(kind, labels, values, currency, dark=False):
    with LOCK:
        fg = '#e3ebe5' if dark else '#214535'
        bg = '#1b251f' if dark else '#ffffff'
        colors = ['#71946c','#91aa73','#c6aa70','#6f9993','#b38782','#8293af']
        fig = Figure(figsize=(8, max(3, min(16, len(labels)*.32))) if kind=='horizontal' else (8,4), dpi=140, facecolor=bg, layout='constrained')
        FigureCanvasAgg(fig)
        ax = fig.subplots(); ax.set_facecolor(bg)
        if not values or not any(values):
            ax.text(.5,.5,'No data to chart',ha='center',va='center',color=fg); ax.set_axis_off()
        elif kind=='pie':
            positive=[(label,value) for label,value in zip(labels,values) if value>0]
            if positive:
                wedges,_,_=ax.pie([v for _,v in positive], colors=colors, autopct='%1.0f%%', pctdistance=.8, wedgeprops={'width':.4}, textprops={'color':fg,'fontsize':9})
                ax.legend(wedges,[label for label,_ in positive],loc='center left',bbox_to_anchor=(1,.5),frameon=False,labelcolor=fg,fontsize=8)
            else: ax.text(.5,.5,'No positive expenses',color=fg,ha='center')
            ax.set_axis_off()
        else:
            positions=list(range(len(values)))
            if kind=='horizontal':
                ax.barh(positions,values,color=[colors[i%len(colors)] for i in positions]); ax.set_yticks(positions,labels,fontsize=9); ax.invert_yaxis(); ax.set_xlabel(currency,color=fg)
            else:
                ax.bar(positions,values,color=[colors[0] if v>=0 else '#b76a5a' for v in values]); ax.set_xticks(positions,labels,rotation=45,ha='right',fontsize=8); ax.set_ylabel(currency,color=fg)
            ax.tick_params(colors=fg); ax.axhline(0,color=fg,linewidth=.5)
            for spine in ax.spines.values(): spine.set_color('#819083')
            ax.grid(axis='x' if kind=='horizontal' else 'y',alpha=.15); ax.set_axisbelow(True)
        output=io.BytesIO(); fig.savefig(output,format='png',facecolor=bg); fig.clear()
        return output.getvalue()
