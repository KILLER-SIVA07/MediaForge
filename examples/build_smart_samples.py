"""Build synthetic presentations that exercise the Smart Animated Video workflow."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.util import Inches


def add(deck, title, text):
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = title
    slide.placeholders[1].text = text
    return slide


def build(directory):
    directory.mkdir(parents=True, exist_ok=True)
    demo = Presentation()
    demo.core_properties.title = 'How a stack works'
    stack = add(demo, 'Stack operations', 'LIFO: last in, first out. Push inserts an item. Pop removes the top item.')
    stack.notes_slide.notes_text_frame.text = 'An everyday analogy is a pile of plates. Remove the top plate first.'
    demo.save(directory / 'smart-stack.pptx')

    math = Presentation()
    math.core_properties.title = 'Pythagoras theorem'
    add(math, 'Pythagoras theorem', 'In a right triangle, the square on the hypotenuse equals the sum of the squares on the other two sides. Label the legs a and b and the hypotenuse c.')
    math.save(directory/'smart-pythagoras.pptx')

    deck = Presentation()
    deck.core_properties.title = 'Learning through diagrams'
    add(deck, 'Learning through diagrams', 'Make invisible processes visible. Explain each change and its result.')
    add(deck, 'Stack and LIFO', 'Push adds an item to the top. Pop removes the most recent item.')
    add(deck, 'Client-server architecture', 'The client sends a request. The server processes it and sends a response.')
    add(deck, 'Pythagoras theorem', 'For a right triangle, the square on the hypotenuse equals the sum of the squares on the legs.')
    add(deck, 'Earth revolves around the Sun', 'Earth follows an orbit around the Sun. The diagram is not to scale.')

    chart_slide = add(deck, 'Business chart', 'Compare the exact monthly sales figures shown below.')
    chart = CategoryChartData()
    chart.categories = ['January', 'February', 'March']
    chart.add_series('Monthly sales', (1250.50, 900.25, 1530.75))
    chart_slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(2), Inches(3), Inches(6), Inches(3), chart)

    table_slide = add(deck, 'Business table', 'Operating income by region, in dollars.')
    table = table_slide.shapes.add_table(4, 2, Inches(2), Inches(3), Inches(6), Inches(2)).table
    for row_index, row in enumerate((('Region', 'Income'), ('North', '$31.25'), ('West', '$18.10'), ('East', '$44.00'))):
        for column, value in enumerate(row):
            table.cell(row_index, column).text = value

    images = add(deck, 'Diagram with an embedded image', 'Find the connection between the violet circle and the green circle.')
    with Image.new('RGB', (410, 200), '#faf4eb') as picture, BytesIO() as file:
        draw = ImageDraw.Draw(picture)
        draw.ellipse((55, 49, 155, 149), fill='#7364ac')
        draw.ellipse((255, 49, 355, 149), fill='#43816c')
        draw.line(((155, 99), (255, 99)), fill='#2c2838', width=8)
        picture.save(file, 'PNG')
        file.seek(0)
        images.shapes.add_picture(file, Inches(3), Inches(3), width=Inches(4))
    images.shapes.add_shape(MSO_SHAPE.OVAL, Inches(1.4), Inches(5.4), Inches(.6), Inches(.6))
    images.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(2.0), Inches(5.7), Inches(6.8), Inches(5.7))
    images.notes_slide.notes_text_frame.text = 'The line indicates a connection, not a change in size.'
    add(deck, 'நீர் சுழற்சி', 'சூரிய வெப்பத்தால் நீர் ஆவியாகிறது. பின்னர் மேகங்கள் உருவாகி மழை பெய்கிறது.')
    add(deck, 'Summary', 'Choose the right visual for each idea. Use a chart for data and a flow diagram for a process.')
    deck.save(directory / 'smart-animated-topics.pptx')


if __name__ == '__main__':
    build(Path(__file__).resolve().parent)
