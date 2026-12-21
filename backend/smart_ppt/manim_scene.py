"""Optional code-owned Manim animation. The input contains timing and palette only."""

import json
from pathlib import Path
import sys


def main(job):
    from manim import Create, FadeIn, Line, Polygon, Scene, Text, VGroup, tempconfig

    settings = json.loads(job.read_text(encoding='utf-8'))
    width, height = settings['size']
    height_in_units = 8 * height / width

    class Pythagoras(Scene):
        def construct(self):
            landscape = width >= height
            extent = min(1.0, height_in_units/6.8)
            shift_x = -.95 if landscape else 0
            shift_y = 0 if landscape else .25

            def position(x,y):
                return (x*extent+shift_x,y*extent+shift_y,0)

            a, b, c = position(-.65,-.22), position(1.10,-.22), position(-.65,1.10)
            colors = ('#4dd8b0','#499ed3','#f4bc53')
            sides = VGroup(*(Line(start,end,color=color,stroke_width=5)
                             for start,end,color in zip((a,c,b),(b,a,c),colors)))
            labels = VGroup(*(Text(letter,color=settings['ink'],font_size=20).move_to(position(x,y))
                              for letter,x,y in [('a',-.95,.43),('b',.24,-.53),('c',.33,.65)]))
            angle = VGroup(Line(a,(a[0]+.20*extent,a[1],0)),
                           Line((a[0]+.20*extent,a[1],0),(a[0]+.20*extent,a[1]+.20*extent,0)),
                           Line((a[0]+.20*extent,a[1]+.20*extent,0),(a[0],a[1]+.20*extent,0)))
            for index, run_time in enumerate(settings['seconds']):
                motion = max(1/settings['fps'], min(1.2, run_time*.75))
                if index == 0:
                    self.play(Create(sides), FadeIn(angle), FadeIn(labels), run_time=motion)
                elif index == 1:
                    squares = VGroup()
                    for start,end,color in zip((a,c,b),(b,a,c),colors):
                        x, y = end[1]-start[1], start[0]-end[0]
                        squares.add(Polygon(start,end,(end[0]+x,end[1]+y,0),(start[0]+x,start[1]+y,0),
                                           color=color,fill_color=color,fill_opacity=.15,stroke_width=3))
                    formula_position = (2.05,0,0) if landscape else (0,-2.25*extent-.38,0)
                    formula = Text('a² + b² = c²',font_size=25,color=settings['ink']).move_to(formula_position)
                    self.play(Create(squares), FadeIn(formula), run_time=motion)
                else:
                    motion = 0
                remainder = run_time-motion
                if remainder >= 1/settings['fps']:
                    self.wait(remainder)

    with tempconfig({'pixel_width':width,'pixel_height':height,'frame_rate':settings['fps'],
                     'frame_width':8,'frame_height':height_in_units,'media_dir':str(job.parent/'manim'),
                     'output_file':'pythagoras','background_color':settings['background'],
                     'disable_caching':True,'verbosity':'ERROR','progress_bar':'none'}):
        Pythagoras().render()


if __name__ == '__main__':
    main(Path(sys.argv[1]))
